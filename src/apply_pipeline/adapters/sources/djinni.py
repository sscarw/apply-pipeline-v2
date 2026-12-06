"""Djinni: vacancies from the JSON-LD on search result pages.

Djinni's RSS has no company, city or salary, so the adapter reads the
schema.org/JobPosting JSON-LD that every result page embeds for search engines (see
`jsonld`). `datePosted` has no offset; it matches the RSS pubDate in Kyiv time.
"""

from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.jsonld import find_job_postings, job_posting_to_vacancy
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

DJINNI_TIMEZONE = ZoneInfo("Europe/Kyiv")


def parse_djinni_page(html: str) -> tuple[list[Vacancy], int]:
    """Return the vacancies on one result page and how many postings were skipped."""
    postings, broken = find_job_postings(html)
    vacancies: list[Vacancy] = []
    skipped = broken

    for posting in postings:
        vacancy = _to_vacancy(posting)
        if vacancy is None:
            skipped += 1
        else:
            vacancies.append(vacancy)

    return vacancies, skipped


def _to_vacancy(posting: dict[str, Any]) -> Vacancy | None:
    identifier = posting.get("identifier")
    if identifier is None:
        return None
    return job_posting_to_vacancy(
        posting,
        source=Source.DJINNI,
        external_id=str(identifier),
        url=str(posting.get("url") or ""),
        default_timezone=DJINNI_TIMEZONE,
    )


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

    async def fetch(self, *, known_ids: frozenset[str] = frozenset()) -> SourceBatch:
        # The list already has every detail: nothing to skip, `known_ids` is unused.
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
