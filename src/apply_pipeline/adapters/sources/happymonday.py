"""Happy Monday: vacancy ids from category pages, the details from each vacancy page.

Happy Monday is a WordPress site with no feed or API for vacancies (its REST API does
not expose them, checked 2026-12-05). A category page (/jobs-search/<slug>) lists 10
vacancies; the vacancy page carries schema.org JobPosting microdata (title, company,
date with offset, full description) and "plates" with the work format, city, level,
English and salary.

robots.txt forbids search queries (`?s=`), multi-value filters and `load_more`, so the
adapter only walks category pages and their /page/N pagination. The site's content
signal is `ai-train=no, use=reference`: we never train on it; vacancies are judged
for one user and linked back to the original page.
"""

import html as html_lib
import re
from collections.abc import Sequence
from datetime import datetime

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.salary import format_salary
from apply_pipeline.adapters.sources.text import clean_text, html_to_text, inner_html_by_attribute
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

BASE_URL = "https://happymonday.ua"
CARD_ID = re.compile(r"data-post-id='(\d+)'")
TITLE = re.compile(r'itemprop="title"[^>]*>(.*?)</h1>', re.DOTALL)
COMPANY = re.compile(
    r'itemprop="hiringOrganization"[^>]*>\s*<span itemprop="name">(.*?)</span>', re.DOTALL
)
PUBLISHED = re.compile(r'itemprop="datePosted">([^<]+)<')
CITY = re.compile(r'itemprop="addressLocality">([^<]+)<')
# A plate ends where the next plate or the block begins; plates hold nested spans.
PLATE = re.compile(
    r'<span class="job_plate (_\w+)[^"]*">(.*?)</span>\s*(?=<span class="job_plate|</div>)',
    re.DOTALL,
)
TOOLTIP_HINTS = ("Рівень англійської",)
WORK_FORMATS = {"Віддалений": "Remote", "Гібридний": "Hybrid"}
# The description element also wraps the dates, the "log in to apply" notice and the
# hidden microdata; the vacancy text ends where the dates begin.
DESCRIPTION_END = '<div class="single-vacancy__date"'


def vacancy_url(external_id: str) -> str:
    return f"{BASE_URL}/jobs/{external_id}"


def parse_happymonday_search(
    page: str, search_url: str, page_number: int
) -> tuple[list[str], bool]:
    """Return the vacancy ids on a category page in order, and whether a next page exists."""
    ids = list(dict.fromkeys(CARD_ID.findall(page)))
    next_page = f"{search_url.rstrip('/')}/page/{page_number + 1}"
    return ids, f'href="{next_page}"' in page


def parse_happymonday_vacancy(page: str, external_id: str) -> Vacancy | None:
    """Build the vacancy from its page; None when a required part is missing."""
    title = _first_text(TITLE, page)
    company = _first_text(COMPANY, page)
    published_at = _published_at(page)
    description_html = inner_html_by_attribute(page, "itemprop", "description")
    if not title or not company or published_at is None or description_html is None:
        return None

    plates = _plates(page)
    try:
        return Vacancy(
            source=Source.HAPPY_MONDAY,
            external_id=external_id,
            url=vacancy_url(external_id),
            title=title,
            company=company,
            description=_with_conditions(_description(description_html), plates),
            published_at=published_at,
            location=_location(page, plates),
            salary_text=format_salary(plates["_jobsalary"]) if "_jobsalary" in plates else None,
        )
    except InvalidVacancyError:
        return None


def _description(description_html: str) -> str:
    return html_to_text(description_html.split(DESCRIPTION_END, 1)[0])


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
        moment = datetime.fromisoformat(match.group(1).strip())
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def _plates(page: str) -> dict[str, str]:
    """Plate kind ("_jobsalary", "_joblevel", ...) to its text; the first plate of a kind."""
    plates: dict[str, str] = {}
    for kind, content in PLATE.findall(page):
        # A plate is one line on the page; its HTML may still contain line breaks.
        text = " ".join(_text(content).split())
        for hint in TOOLTIP_HINTS:
            text = text.removesuffix(hint).strip()
        if text:
            plates.setdefault(kind, text)
    return plates


def _location(page: str, plates: dict[str, str]) -> str | None:
    parts: list[str] = []
    work_format = WORK_FORMATS.get(plates.get("_jobremote", ""))
    if work_format:
        parts.append(work_format)

    cities = [city.strip() for city in plates.get("_joblocation", "").split(",") if city.strip()]
    if not cities:
        cities = [_text(city) for city in CITY.findall(page)]
    parts.extend(city for city in cities if city)
    return ", ".join(dict.fromkeys(parts)) or None


def _with_conditions(description: str, plates: dict[str, str]) -> str:
    """The level, English and employment type matter to the judge but are not in the text."""
    labels = {"_joblevel": "Рівень", "_jobenglish": "Англійська", "_jobtype": "Зайнятість"}
    conditions = [f"- {label}: {plates[kind]}" for kind, label in labels.items() if kind in plates]
    if not conditions:
        return description
    return description + "\n\nУмови вакансії:\n" + "\n".join(conditions)


class HappyMondaySource:
    """Reads the configured Happy Monday categories, then every vacancy page found on them."""

    def __init__(self, http: PoliteHttp, *, search_urls: Sequence[str], max_pages: int) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        self._http = http
        self._search_urls = tuple(search_urls)
        self._max_pages = max_pages

    @property
    def source(self) -> Source:
        return Source.HAPPY_MONDAY

    async def fetch(self, *, known_ids: frozenset[str] = frozenset()) -> SourceBatch:
        # Each vacancy costs a request and a pause: ids with fresh stored details are
        # only reported as seen.
        found: dict[str, Vacancy] = {}
        skipped = 0
        errors: list[str] = []
        seen: list[str] = []

        try:
            ids = await self._collect_ids(errors)
            for external_id in ids:
                if external_id in known_ids:
                    seen.append(external_id)
                    continue
                url = vacancy_url(external_id)
                try:
                    response = await self._http.get(url)
                except SourceFetchError as error:
                    errors.append(str(error))
                    continue

                vacancy = None
                if not response.is_redirect:
                    vacancy = parse_happymonday_vacancy(response.text, external_id)
                if vacancy is None:
                    skipped += 1
                else:
                    found[vacancy.key] = vacancy
        except SourceBlockedError as error:
            return SourceBatch(
                Source.HAPPY_MONDAY,
                tuple(found.values()),
                skipped,
                (*errors, str(error)),
                blocked=True,
                seen_ids=tuple(seen),
            )

        return SourceBatch(
            Source.HAPPY_MONDAY, tuple(found.values()), skipped, tuple(errors), seen_ids=tuple(seen)
        )

    async def _collect_ids(self, errors: list[str]) -> list[str]:
        """Ids from all categories, first seen first; a vacancy in two is read once."""
        ids: dict[str, None] = {}
        for search_url in self._search_urls:
            for page in range(1, self._max_pages + 1):
                url = search_url if page == 1 else f"{search_url.rstrip('/')}/page/{page}"
                try:
                    response = await self._http.get(url)
                except SourceFetchError as error:
                    errors.append(str(error))
                    break

                if response.is_redirect:
                    break

                page_ids, has_next = parse_happymonday_search(response.text, search_url, page)
                ids.update(dict.fromkeys(page_ids))
                if not page_ids or not has_next:
                    break
        return list(ids)
