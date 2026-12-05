"""work.ua: vacancy ids from search pages, the details from each vacancy page.

work.ua has no RSS and no JSON-LD (checked 2026-12-05), so the adapter reads HTML.
A search page lists 14 vacancies with only a short preview; the full description,
salary, company and place come from the vacancy page, one request per vacancy.

robots.txt allows search and vacancy pages but forbids most filter parameters
(`experience=`, `salaryfrom=`, `days=`, `sort=` ...), so searches are plain category
URLs like /jobs-python/ and the filtering happens later, in our own code.
"""

import html as html_lib
import re
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.text import clean_text, html_to_text, inner_html_by_id
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

BASE_URL = "https://www.work.ua"
VACANCY_LINK = re.compile(r'href="/jobs/(\d+)/"')
TITLE = re.compile(r'<h1[^>]*id="h1-name"[^>]*>(.*?)</h1>', re.DOTALL)
PUBLISHED = re.compile(r'<time datetime="([^"]+)"')
STRONG = re.compile(r'<span class="strong-500">(.*?)</span>', re.DOTALL)
# Below the description: requirement lines with a tick icon ("Досвід роботи від 2
# років.") and skill labels. Both matter to the judge, so they join the description.
REQUIREMENT = re.compile(
    r'<span class="glyphicon glyphicon-tick[^"]*glyphicon-large"></span>(.*?)</li>', re.DOTALL
)
SKILL = re.compile(r'<li class="[^"]*label-skill[^"]*"><span[^>]*>(.*?)</span></li>', re.DOTALL)
NUMBER = re.compile(r"\d[\d\s]*")
CURRENCIES = {"грн": "UAH", "$": "USD", "€": "EUR"}
MAX_AMOUNTS = 2  # "from" or "from-to"
# The page shows Kyiv time without an offset.
WORK_UA_TIMEZONE = ZoneInfo("Europe/Kyiv")


def vacancy_url(external_id: str) -> str:
    return f"{BASE_URL}/jobs/{external_id}/"


def parse_workua_search(page: str) -> tuple[list[str], bool]:
    """Return the vacancy ids on a search page in page order, and whether a next page exists."""
    ids = list(dict.fromkeys(VACANCY_LINK.findall(page)))
    return ids, "<span>Наступна</span>" in page and 'class="link-icon"' in page


def parse_workua_vacancy(page: str, external_id: str) -> Vacancy | None:
    """Build the vacancy from its page; None when a required part is missing."""
    title = _first_text(TITLE, page)
    company = _first_text(STRONG, _detail(page, "Дані про компанію") or "")
    published_at = _published_at(page)
    description_html = inner_html_by_id(page, "job-description")
    if not title or not company or published_at is None or description_html is None:
        return None

    description = _with_requirements(html_to_text(description_html), page)

    try:
        return Vacancy(
            source=Source.WORK_UA,
            external_id=external_id,
            url=vacancy_url(external_id),
            title=title,
            company=company,
            description=description,
            published_at=published_at,
            location=_location(page),
            salary_text=_salary(page),
        )
    except InvalidVacancyError:
        return None


def _with_requirements(description: str, page: str) -> str:
    sections = [description]
    requirements = [line for line in map(_text, REQUIREMENT.findall(page)) if line]
    if requirements:
        sections.append("Ключові вимоги:\n" + "\n".join(f"- {line}" for line in requirements))
    skills = list(dict.fromkeys(skill for skill in map(_text, SKILL.findall(page)) if skill))
    if skills:
        sections.append("Навички: " + ", ".join(skills))
    return "\n\n".join(sections)


def _detail(page: str, title: str) -> str | None:
    """The contents of the info line whose icon has this title ("Зарплата", ...)."""
    match = re.search(rf'title="{re.escape(title)}"></span>(.*?)</li>', page, re.DOTALL)
    return match.group(1) if match else None


def _text(fragment: str) -> str:
    return clean_text(html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment)))


def _first_text(pattern: re.Pattern[str], page: str) -> str | None:
    match = pattern.search(page)
    if match is None:
        return None
    return _text(match.group(1)) or None


def _published_at(page: str) -> datetime | None:
    match = PUBLISHED.search(page)
    if match is None:
        return None
    try:
        moment = datetime.fromisoformat(match.group(1))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=WORK_UA_TIMEZONE)


def _location(page: str) -> str | None:
    """ "Remote" for remote work, else the city: the address line starts with it."""
    parts: list[str] = []
    place = _detail(page, "Місце роботи")
    if place is not None and "дистанційн" in _text(place).lower():
        parts.append("Remote")

    address = _detail(page, "Адреса роботи")
    if address is not None:
        city = _text(address).split(",")[0].strip()
        if city:
            parts.append(city)

    return ", ".join(parts) or None


def _salary(page: str) -> str | None:
    """ "35000-85000 UAH/month" when the amount is readable, else the text as shown."""
    line = _detail(page, "Зарплата")
    shown = _first_text(STRONG, line) if line is not None else None
    if not shown:
        return None

    currency = next((code for sign, code in CURRENCIES.items() if sign in shown), None)
    amounts = ["".join(number.split()) for number in NUMBER.findall(shown)]
    if currency is None or not 1 <= len(amounts) <= MAX_AMOUNTS:
        return shown
    return f"{'-'.join(amounts)} {currency}/month"


class WorkUaSource:
    """Reads the configured work.ua searches, then every vacancy page found on them."""

    def __init__(self, http: PoliteHttp, *, search_urls: Sequence[str], max_pages: int) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        self._http = http
        self._search_urls = tuple(search_urls)
        self._max_pages = max_pages

    @property
    def source(self) -> Source:
        return Source.WORK_UA

    async def fetch(self) -> SourceBatch:
        # D8.2: skip the vacancy pages of ids that are already stored and fresh;
        # each one costs a request and a few seconds of pause.
        found: dict[str, Vacancy] = {}
        skipped = 0
        errors: list[str] = []

        try:
            ids = await self._collect_ids(errors)
            for external_id in ids:
                url = vacancy_url(external_id)
                try:
                    response = await self._http.get(url)
                except SourceFetchError as error:
                    # A vacancy closed between the search and now: the others are fine.
                    errors.append(str(error))
                    continue

                vacancy = None
                if not response.is_redirect:
                    vacancy = parse_workua_vacancy(response.text, external_id)
                if vacancy is None:
                    skipped += 1
                else:
                    found[vacancy.key] = vacancy
        except SourceBlockedError as error:
            return SourceBatch(
                Source.WORK_UA, tuple(found.values()), skipped, (*errors, str(error)), True
            )

        return SourceBatch(Source.WORK_UA, tuple(found.values()), skipped, tuple(errors))

    async def _collect_ids(self, errors: list[str]) -> list[str]:
        """Ids from all searches, first seen first; a vacancy in two searches is read once."""
        ids: dict[str, None] = {}
        for search_url in self._search_urls:
            for page in range(1, self._max_pages + 1):
                url = _page_url(search_url, page)
                try:
                    response = await self._http.get(url)
                except SourceFetchError as error:
                    errors.append(str(error))
                    break

                if response.is_redirect:
                    break

                page_ids, has_next = parse_workua_search(response.text)
                ids.update(dict.fromkeys(page_ids))
                if not page_ids or not has_next:
                    break
        return list(ids)


def _page_url(search_url: str, page: int) -> str:
    if page == 1:
        return search_url
    return str(httpx.URL(search_url).copy_set_param("page", page))
