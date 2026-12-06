"""Remote OK: the latest remote vacancies from the public JSON API.

One request returns about 100 recent vacancies with the full description, so the
whole source costs a single request per run. The first element of the response is
not a vacancy but the API terms: link back to the vacancy on Remote OK (a plain,
followed link) and name Remote OK as the source; the logo needs written permission.
We store the Remote OK URL as the vacancy URL and show the source name next to it.

The API encodes text twice (UTF-8 bytes read as Latin-1 and encoded again: "â"
instead of "—"; 91 of 99 vacancies on 2026-12-05), so every text field is repaired.

Most vacancies are limited to a country ("US Only"); that goes into the location,
and the location filters drop what the user cannot take.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.text import html_to_text
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source


def parse_remoteok_feed(data: object, *, tags: Sequence[str] = ()) -> tuple[list[Vacancy], int]:
    """Return the vacancies of one API response and how many were skipped.

    With `tags`, only vacancies having at least one of them are kept; the others are
    neither returned nor counted as skipped. Raises ValueError when the response is
    not the expected list.
    """
    if not isinstance(data, list):
        raise ValueError("not a Remote OK feed: expected a list")

    wanted = {tag.lower() for tag in tags}
    vacancies: list[Vacancy] = []
    skipped = 0
    for item in data:
        if not isinstance(item, dict) or "legal" in item:
            continue
        if wanted and not wanted & {str(tag).lower() for tag in item.get("tags") or []}:
            continue

        vacancy = _to_vacancy(item)
        if vacancy is None:
            skipped += 1
        else:
            vacancies.append(vacancy)
    return vacancies, skipped


def _to_vacancy(item: dict[str, Any]) -> Vacancy | None:
    identifier = item.get("id")
    published_at = _published_at(item.get("date"))
    if identifier is None or published_at is None:
        return None

    try:
        return Vacancy(
            source=Source.REMOTE_OK,
            external_id=str(identifier),
            url=str(item.get("url") or ""),
            title=_repaired(item.get("position")).strip(),
            company=_repaired(item.get("company")).strip(),
            description=html_to_text(_repaired(item.get("description"))),
            published_at=published_at,
            location=_location(_repaired(item.get("location"))),
            salary_text=_salary(item.get("salary_min"), item.get("salary_max")),
        )
    except InvalidVacancyError:
        return None


def repair_double_encoding(text: str) -> str:
    """Undo UTF-8 that was decoded as Latin-1 and encoded again; other text is kept."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        # Characters beyond Latin-1, or bytes that are not UTF-8: not this damage.
        return text


def _repaired(value: object) -> str:
    return repair_double_encoding(str(value or ""))


def _published_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def _location(region: str) -> str:
    """Every vacancy is remote; the rest is who may take it ("US Only", "Europe")."""
    region = region.strip()
    return f"Remote, {region}" if region else "Remote"


def _salary(low: object, high: object) -> str | None:
    """Remote OK salaries are yearly, in US dollars; 0 means "not stated"."""
    amounts = [str(value) for value in (low, high) if isinstance(value, int) and value > 0]
    if not amounts:
        return None
    return f"{'-'.join(dict.fromkeys(amounts))} USD/year"


class RemoteOkSource:
    """Reads the Remote OK API once per run."""

    def __init__(self, http: PoliteHttp, *, api_url: str, tags: Sequence[str] = ()) -> None:
        self._http = http
        self._api_url = api_url
        self._tags = tuple(tags)

    @property
    def source(self) -> Source:
        return Source.REMOTE_OK

    async def fetch(self, *, known_ids: frozenset[str] = frozenset()) -> SourceBatch:
        # The list already has every detail: nothing to skip, `known_ids` is unused.
        try:
            response = await self._http.get(self._api_url)
            vacancies, skipped = parse_remoteok_feed(response.json(), tags=self._tags)
        except SourceBlockedError as error:
            return SourceBatch(Source.REMOTE_OK, (), 0, (str(error),), True)
        except SourceFetchError as error:
            return SourceBatch(Source.REMOTE_OK, (), 0, (str(error),))
        except ValueError as error:
            return SourceBatch(Source.REMOTE_OK, (), 0, (f"{self._api_url}: {error}",))

        unique = {vacancy.key: vacancy for vacancy in vacancies}
        return SourceBatch(Source.REMOTE_OK, tuple(unique.values()), skipped)
