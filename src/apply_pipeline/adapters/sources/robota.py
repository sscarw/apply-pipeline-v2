"""robota.ua: vacancies from the JSON API behind the site.

The site itself sits behind a Cloudflare challenge, which we never try to pass. The
API host `api.robota.ua` answers plain requests, and its robots.txt only closes
/swagger, /ui and /playground. It is the site's internal API, not a documented one:
when it changes, this adapter breaks loudly (the batch becomes unhealthy).

A search returns 20 short results; the full description needs one more request per
vacancy. City names come in Russian whatever the language parameters say, so the
common ones are mapped to Ukrainian here; the city dictionary endpoint is behind the
challenge too.
"""

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.text import html_to_text
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

API_URL = "https://api.robota.ua"
SITE_URL = "https://robota.ua"
# Dates come without an offset, in Kyiv time ("9 hours ago" on the site matched).
ROBOTA_TIMEZONE = ZoneInfo("Europe/Kyiv")
REMOTE_SCHEDULE_ID = 3  # "віддалена робота" in /dictionary/schedule
HTML_TAG = re.compile(r"<[a-zA-Z][^>]*>")

CITY_NAMES: Mapping[str, str] = {
    "Киев": "Київ",
    "Львов": "Львів",
    "Харьков": "Харків",
    "Одесса": "Одеса",
    "Днепр": "Дніпро",
    "Запорожье": "Запоріжжя",
    "Винница": "Вінниця",
    "Ивано-Франковск": "Івано-Франківськ",
    "Тернополь": "Тернопіль",
    "Луцк": "Луцьк",
    "Ровно": "Рівне",
    "Житомир": "Житомир",
    "Чернигов": "Чернігів",
    "Черкассы": "Черкаси",
    "Полтава": "Полтава",
    "Сумы": "Суми",
    "Хмельницкий": "Хмельницький",
    "Черновцы": "Чернівці",
    "Ужгород": "Ужгород",
    "Николаев": "Миколаїв",
    "Херсон": "Херсон",
    "Кропивницкий": "Кропивницький",
    "Кривой Рог": "Кривий Ріг",
    "Белая Церковь": "Біла Церква",
    "Борисполь": "Бориспіль",
    "Бровары": "Бровари",
    "Ирпень": "Ірпінь",
    "Каменец-Подольский": "Кам'янець-Подільський",
    "Мукачево": "Мукачево",
    "Краматорск": "Краматорськ",
    "Яворов": "Яворів",
    "Другие страны": "Інші країни",
}


def vacancy_api_url(external_id: str) -> str:
    return f"{API_URL}/vacancy?id={external_id}"


def parse_robota_search(data: object) -> list[str]:
    """Return the vacancy ids of one search response, in its order.

    Raises ValueError when the response does not look like a search result.
    """
    documents = data.get("documents") if isinstance(data, dict) else None
    if not isinstance(documents, list):
        raise ValueError("not a robota.ua search response: no documents list")
    return [
        str(document["id"])
        for document in documents
        if isinstance(document, dict) and isinstance(document.get("id"), int)
    ]


def parse_robota_vacancy(data: object) -> Vacancy | None:
    """Build the vacancy from the detail response; None for a closed or broken one."""
    if not isinstance(data, dict) or data.get("isActive") is False:
        return None

    identifier = data.get("id")
    company = data.get("companyName")
    published_at = _published_at(data.get("date"))
    if not isinstance(identifier, int) or not company or published_at is None:
        return None

    description = str(data.get("description") or "")
    text = html_to_text(description) if HTML_TAG.search(description) else description.strip()

    try:
        return Vacancy(
            source=Source.ROBOTA_UA,
            external_id=str(identifier),
            url=_site_url(data, identifier),
            title=str(data.get("name") or ""),
            company=str(company).strip(),
            description=text,
            published_at=published_at,
            location=_location(data),
            salary_text=_salary(data),
        )
    except InvalidVacancyError:
        return None


def _site_url(data: dict[str, Any], identifier: int) -> str:
    company_id = data.get("notebookId")
    return f"{SITE_URL}/company{company_id}/vacancy{identifier}"


def _published_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=ROBOTA_TIMEZONE)


def _location(data: dict[str, Any]) -> str | None:
    parts: list[str] = []
    if data.get("scheduleId") == REMOTE_SCHEDULE_ID:
        parts.append("Remote")
    city = str(data.get("cityName") or "").strip()
    if city:
        parts.append(CITY_NAMES.get(city, city))
    return ", ".join(parts) or None


def _salary(data: dict[str, Any]) -> str | None:
    """Salaries on robota.ua are monthly, in hryvnias; 0 means "not stated"."""
    low, high, single = (_positive(data.get(key)) for key in ("salaryFrom", "salaryTo", "salary"))
    if low and high:
        return f"{low}-{high} UAH/month"
    amount = low or high or single
    return f"{amount} UAH/month" if amount else None


def _positive(value: object) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


class RobotaUaSource:
    """Reads the configured robota.ua API searches, then each vacancy's details."""

    def __init__(self, http: PoliteHttp, *, search_urls: Sequence[str], max_pages: int) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        self._http = http
        self._search_urls = tuple(search_urls)
        self._max_pages = max_pages

    @property
    def source(self) -> Source:
        return Source.ROBOTA_UA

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
                url = vacancy_api_url(external_id)
                try:
                    response = await self._http.get(url)
                    data = response.json()
                except SourceFetchError as error:
                    errors.append(str(error))
                    continue
                except ValueError:
                    errors.append(f"{url}: not JSON")
                    continue

                vacancy = parse_robota_vacancy(data)
                if vacancy is None:
                    skipped += 1
                else:
                    found[vacancy.key] = vacancy
        except SourceBlockedError as error:
            return SourceBatch(
                Source.ROBOTA_UA,
                tuple(found.values()),
                skipped,
                (*errors, str(error)),
                blocked=True,
                seen_ids=tuple(seen),
            )

        return SourceBatch(
            Source.ROBOTA_UA, tuple(found.values()), skipped, tuple(errors), seen_ids=tuple(seen)
        )

    async def _collect_ids(self, errors: list[str]) -> list[str]:
        """Ids from all searches, first seen first; a vacancy in two searches is read once."""
        ids: dict[str, None] = {}
        for search_url in self._search_urls:
            for page in range(self._max_pages):
                url = str(httpx.URL(search_url).copy_set_param("page", page))
                try:
                    response = await self._http.get(url)
                    page_ids = parse_robota_search(response.json())
                except SourceFetchError as error:
                    errors.append(str(error))
                    break
                except ValueError as error:
                    errors.append(f"{url}: {error}")
                    break

                ids.update(dict.fromkeys(page_ids))
                if not page_ids:
                    break
        return list(ids)
