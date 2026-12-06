"""State Employment Service (ДЦЗ): the daily list of open vacancies on data.gov.ua.

The dataset "Перелік актуальних вакансій станом на дату" gets a new XML file on
working days: every open vacancy registered with the employment centres, ~33 000 of
them, ~117 MB (checked 2026-12-05). The adapter asks the data.gov.ua (CKAN) API for
the newest file, streams it to a temporary file and parses it element by element.

Quirks of the file:
- the CDATA markers lost their "<": text arrives as "![CDATA[кухар]]";
- `company` is the employment centre ("1405, Миколаївська філія ..."), the employer
  is not published, so the centre stands in for it;
- `pubdate` is the registration date, and old vacancies stay open for years;
- salaries can have kopecks ("25367.85₴ за місяць").
Contact phones and e-mails are in the file but never stored.

The dataset is sometimes not updated for weeks (newest file on 2026-12-05 was from
2026-11-13); a stale file is still read, but the batch reports it.
"""

import asyncio
import re
import tempfile
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import IO
from xml.etree.ElementTree import Element, ParseError
from zoneinfo import ZoneInfo

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import iterparse

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.salary import format_salary
from apply_pipeline.adapters.sources.text import html_to_text
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

BROKEN_CDATA = re.compile(r"^!\[CDATA\[(.*)\]\]$", re.DOTALL)
CENTRE_CODE = re.compile(r"^\d+,\s*")
KOPECKS = re.compile(r"(\d)[.,]\d{1,2}(?!\d)")
DCZ_TIMEZONE = ZoneInfo("Europe/Kyiv")
CITY_PREFIX = "М."  # "М.Київ, Печерський"
SETTLEMENT_INDEX = 3  # oblast, raion, hromada, settlement[, city district]
# The description is a list of "Label:" paragraphs, each followed by its value.
LABEL_AND_VALUE = re.compile(r":\n\n(?=\S)")


def latest_xml_file(package: object) -> tuple[str, datetime]:
    """URL and upload time (UTC) of the newest XML file in a CKAN package_show response.

    Raises ValueError when the response has no XML file.
    """
    result = package.get("result") if isinstance(package, dict) else None
    resources = result.get("resources") if isinstance(result, dict) else None
    if not isinstance(resources, list):
        raise ValueError("not a data.gov.ua package response: no resources")

    files: list[tuple[datetime, str]] = []
    for resource in resources:
        if not isinstance(resource, dict) or str(resource.get("format")).upper() != "XML":
            continue
        uploaded = _uploaded_at(resource.get("created"))
        url = resource.get("url")
        if uploaded is not None and isinstance(url, str) and url.startswith("https://"):
            files.append((uploaded, url))

    if not files:
        raise ValueError("the dataset has no XML file")
    uploaded, url = max(files)
    return url, uploaded


def parse_dcz_xml(source: IO[bytes], *, keywords: Sequence[str] = ()) -> tuple[list[Vacancy], int]:
    """Return the vacancies in the file and how many were skipped as broken.

    With `keywords`, only vacancies whose title contains one of them (any case) are
    kept; the others are neither returned nor counted. Raises ValueError when the file
    is not readable XML.
    """
    wanted = [keyword.lower() for keyword in keywords]
    vacancies: list[Vacancy] = []
    skipped = 0
    try:
        for _event, element in iterparse(source, events=("end",)):
            if element.tag != "job":
                continue
            title = _field(element, "name")
            if not wanted or any(keyword in title.lower() for keyword in wanted):
                vacancy = _to_vacancy(element, title)
                if vacancy is None:
                    skipped += 1
                else:
                    vacancies.append(vacancy)
            # The file is large: drop every parsed vacancy from memory.
            element.clear()
    except (ParseError, DefusedXmlException) as error:
        raise ValueError(f"not readable XML: {error}") from error
    return vacancies, skipped


def _field(element: Element, tag: str) -> str:
    text = (element.findtext(tag) or "").strip()
    match = BROKEN_CDATA.match(text)
    return (match.group(1) if match else text).strip()


def _to_vacancy(element: Element, title: str) -> Vacancy | None:
    published_at = _registered_at(_field(element, "pubdate"))
    if published_at is None:
        return None

    salary = _field(element, "salary")
    try:
        return Vacancy(
            source=Source.DCZ,
            external_id=element.get("id") or "",
            url=_field(element, "link"),
            title=title[:1].upper() + title[1:],
            company=CENTRE_CODE.sub("", _field(element, "company")),
            description=LABEL_AND_VALUE.sub(": ", html_to_text(_field(element, "description"))),
            published_at=published_at,
            location=_location(_field(element, "region")),
            salary_text=format_salary(KOPECKS.sub(r"\1", salary)) if salary else None,
        )
    except InvalidVacancyError:
        return None


def _registered_at(value: str) -> datetime | None:
    try:
        day = datetime.strptime(value, "%d.%m.%Y")
    except ValueError:
        return None
    return day.replace(tzinfo=DCZ_TIMEZONE)


def _uploaded_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    # CKAN stores times in UTC without an offset.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _location(region: str) -> str | None:
    """ "Суми, Сумська область" from the full address; "Київ" for the capital."""
    parts = [part.strip() for part in region.split(",") if part.strip()]
    if not parts:
        return None
    if parts[0].startswith(CITY_PREFIX):
        return parts[0].removeprefix(CITY_PREFIX).strip()
    if len(parts) > SETTLEMENT_INDEX:
        return f"{parts[SETTLEMENT_INDEX]}, {parts[0]}"
    return ", ".join(parts)


class DczSource:
    """Reads the newest file of the employment service dataset once per run."""

    def __init__(
        self,
        http: PoliteHttp,
        *,
        dataset_url: str,
        keywords: Sequence[str],
        max_age_days: int,
        max_bytes: int,
        clock: Callable[[], datetime],
    ) -> None:
        if max_age_days < 1 or max_bytes < 1:
            raise ValueError("max_age_days and max_bytes must be positive")
        self._http = http
        self._dataset_url = dataset_url
        self._keywords = tuple(keywords)
        self._max_age = timedelta(days=max_age_days)
        self._max_bytes = max_bytes
        self._clock = clock

    @property
    def source(self) -> Source:
        return Source.DCZ

    async def fetch(self, *, known_ids: frozenset[str] = frozenset()) -> SourceBatch:
        # The list already has every detail: nothing to skip, `known_ids` is unused.
        errors: list[str] = []
        try:
            response = await self._http.get(self._dataset_url)
            file_url, uploaded_at = latest_xml_file(response.json())
            if self._clock() - uploaded_at > self._max_age:
                errors.append(f"dataset is stale: the newest file is from {uploaded_at:%Y-%m-%d}")

            with tempfile.TemporaryFile() as file:
                await self._http.download(file_url, file, max_bytes=self._max_bytes)
                file.seek(0)
                # Parsing ~117 MB takes a couple of seconds: keep the event loop free.
                vacancies, skipped = await asyncio.to_thread(
                    parse_dcz_xml, file, keywords=self._keywords
                )
        except SourceBlockedError as error:
            return SourceBatch(Source.DCZ, (), 0, (*errors, str(error)), True)
        except SourceFetchError as error:
            return SourceBatch(Source.DCZ, (), 0, (*errors, str(error)))
        except ValueError as error:
            return SourceBatch(Source.DCZ, (), 0, (*errors, f"{self._dataset_url}: {error}"))

        unique = {vacancy.key: vacancy for vacancy in vacancies}
        return SourceBatch(Source.DCZ, tuple(unique.values()), skipped, tuple(errors))
