"""schema.org JobPosting in JSON-LD: the structured data job sites embed for search engines.

Djinni result pages, Remote OK vacancy pages and many company career pages carry it.
It has the full description and machine-readable salary, place and company, and it
changes far less often than a page layout.
"""

import json
import re
from datetime import datetime, tzinfo
from typing import Any

from apply_pipeline.adapters.sources.text import clean_text, html_to_text
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.transitions import Source

JSON_LD = re.compile(
    r'<script[^>]*\stype="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
)
HTML_TAG = re.compile(r"<[a-zA-Z][^>]*>")
REMOTE = "TELECOMMUTE"
PERIODS = {"HOUR": "/hour", "DAY": "/day", "WEEK": "/week", "MONTH": "/month", "YEAR": "/year"}


def find_job_postings(html: str) -> tuple[list[dict[str, Any]], int]:
    """Return the JobPosting objects on a page and how many JSON-LD blocks were broken."""
    postings: list[dict[str, Any]] = []
    broken = 0
    for block in JSON_LD.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            broken += 1
            continue

        items = data if isinstance(data, list) else _dict(data).get("@graph", [data])
        postings.extend(
            item for item in items if isinstance(item, dict) and _is_job_posting(item.get("@type"))
        )
    return postings, broken


def job_posting_to_vacancy(
    posting: dict[str, Any],
    *,
    source: Source,
    external_id: str,
    url: str,
    default_timezone: tzinfo,
) -> Vacancy | None:
    """Build a vacancy; None when the company or the date is missing or invalid.

    `default_timezone` is applied to a `datePosted` without an offset.
    """
    company = _dict(posting.get("hiringOrganization")).get("name")
    published_at = _published_at(posting.get("datePosted"), default_timezone)
    if not company or published_at is None:
        return None

    description = str(posting.get("description") or "")
    text = html_to_text(description) if HTML_TAG.search(description) else clean_text(description)

    try:
        return Vacancy(
            source=source,
            external_id=external_id,
            url=url,
            title=clean_text(str(posting.get("title") or "")),
            company=str(company).strip(),
            description=text,
            published_at=published_at,
            location=_location(posting),
            salary_text=_salary(posting.get("baseSalary")),
        )
    except InvalidVacancyError:
        return None


def _is_job_posting(kind: object) -> bool:
    return kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind)


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _published_at(value: object, default_timezone: tzinfo) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=default_timezone)


def _location(posting: dict[str, Any]) -> str | None:
    """ "Remote", the cities, or the region the candidate must live in; joined by commas."""
    parts: list[str] = []
    if posting.get("jobLocationType") == REMOTE:
        parts.append("Remote")

    for place in _list(posting.get("jobLocation")):
        cities = _dict(_dict(place).get("address")).get("addressLocality")
        for city in _list(cities):
            # Remote OK fills every address field with "Anywhere".
            if city and city != "Anywhere":
                parts.append(str(city))

    if len(parts) <= 1:
        parts.extend(_regions(posting.get("applicantLocationRequirements")))

    return ", ".join(dict.fromkeys(parts)) or None


def _list(value: object) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _regions(requirements: object) -> list[str]:
    regions: list[str] = []
    for item in _list(requirements):
        address = _dict(_dict(item).get("address"))
        region = address.get("addressRegion") or address.get("addressCountry")
        region = region or _dict(item).get("name")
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
    period = PERIODS.get(str(value.get("unitText") or "").upper(), "")
    return f"{amount} {currency}{period}".strip()


def _number(value: object) -> str:
    return f"{value:g}" if isinstance(value, int | float) else str(value)
