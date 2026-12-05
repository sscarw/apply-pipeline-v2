"""Djinni: vacancies from the JSON-LD on search result pages.

Djinni's RSS has no company, city or salary, so the adapter reads the
schema.org/JobPosting JSON-LD that every result page embeds for search engines. It
has the full description and machine-readable salary, location and company, and it
changes far less often than the page layout.
"""

import json
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.text import clean_text, html_to_text
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

JSON_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)
HTML_TAG = re.compile(r"<[a-zA-Z][^>]*>")
# datePosted has no offset; it matches the RSS pubDate in Kyiv time.
DJINNI_TIMEZONE = ZoneInfo("Europe/Kyiv")
REMOTE = "TELECOMMUTE"


def parse_djinni_page(html: str) -> tuple[list[Vacancy], int]:
    """Return the vacancies on one result page and how many postings were skipped."""
    vacancies: list[Vacancy] = []
    skipped = 0

    for block in JSON_LD.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            skipped += 1
            continue

        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            vacancy = _to_vacancy(item)
            if vacancy is None:
                skipped += 1
            else:
                vacancies.append(vacancy)

    return vacancies, skipped


def _to_vacancy(posting: dict[str, Any]) -> Vacancy | None:
    company = _dict(posting.get("hiringOrganization")).get("name")
    identifier = posting.get("identifier")
    published_at = _published_at(posting.get("datePosted"))
    if not company or identifier is None or published_at is None:
        return None

    description = str(posting.get("description") or "")
    text = html_to_text(description) if HTML_TAG.search(description) else clean_text(description)

    try:
        return Vacancy(
            source=Source.DJINNI,
            external_id=str(identifier),
            url=str(posting.get("url") or ""),
            title=str(posting.get("title") or ""),
            company=str(company).strip(),
            description=text,
            published_at=published_at,
            location=_location(posting),
            salary_text=_salary(posting.get("baseSalary")),
        )
    except InvalidVacancyError:
        return None


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _published_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=DJINNI_TIMEZONE)


def _location(posting: dict[str, Any]) -> str | None:
    """ "Remote", the cities, or the region the candidate must live in; joined by commas."""
    parts: list[str] = []
    if posting.get("jobLocationType") == REMOTE:
        parts.append("Remote")

    cities = _dict(_dict(posting.get("jobLocation")).get("address")).get("addressLocality")
    if isinstance(cities, str):
        cities = [cities]
    if isinstance(cities, list):
        parts.extend(str(city) for city in cities if city)

    if len(parts) <= 1:
        parts.extend(_regions(posting.get("applicantLocationRequirements")))

    return ", ".join(dict.fromkeys(parts)) or None


def _regions(requirements: object) -> list[str]:
    items = requirements if isinstance(requirements, list) else [requirements]
    regions: list[str] = []
    for item in items:
        address = _dict(_dict(item).get("address"))
        region = address.get("addressRegion") or address.get("addressCountry")
        if region:
            regions.append(str(region))
    return regions


def _salary(base_salary: object) -> str | None:
    salary = _dict(base_salary)
    value = _dict(salary.get("value"))
    low, high = value.get("minValue"), value.get("maxValue")
    if low is None and high is None:
        return None

    amount = f"{_number(low)}-{_number(high)}" if low and high else _number(low or high)
    currency = salary.get("currency") or ""
    period = "/month" if value.get("unitText") == "MONTH" else ""
    return f"{amount} {currency}{period}".strip()


def _number(value: object) -> str:
    return f"{value:g}" if isinstance(value, int | float) else str(value)


class DjinniSource:
    """Reads the configured Djinni searches, a few result pages each."""

    def __init__(self, http: PoliteHttp, *, search_urls: Sequence[str], max_pages: int) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        self._http = http
        self._search_urls = tuple(search_urls)
        self._max_pages = max_pages

    @property
    def source(self) -> Source:
        return Source.DJINNI

    async def fetch(self) -> SourceBatch:
        found: dict[str, Vacancy] = {}
        skipped = 0
        errors: list[str] = []

        try:
            for search_url in self._search_urls:
                for page in range(1, self._max_pages + 1):
                    url = _page_url(search_url, page)
                    try:
                        response = await self._http.get(url)
                    except SourceFetchError as error:
                        errors.append(str(error))
                        break

                    # Past the last page Djinni redirects to the first one.
                    if response.is_redirect:
                        break

                    vacancies, page_skipped = parse_djinni_page(response.text)
                    skipped += page_skipped
                    if not vacancies:
                        break
                    for vacancy in vacancies:
                        found.setdefault(vacancy.key, vacancy)
        except SourceBlockedError as error:
            return SourceBatch(
                Source.DJINNI, tuple(found.values()), skipped, (*errors, str(error)), True
            )

        return SourceBatch(Source.DJINNI, tuple(found.values()), skipped, tuple(errors))


def _page_url(search_url: str, page: int) -> str:
    if page == 1:
        return search_url
    return str(httpx.URL(search_url).copy_set_param("page", page))
