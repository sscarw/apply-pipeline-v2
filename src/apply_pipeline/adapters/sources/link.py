"""Reads one vacancy from a link a user added by hand.

The host decides how the page is read: the sources we collect from get their own
parser and keep their own id, so a vacancy added by link and the same vacancy
collected later are one vacancy. Any other site is read from its schema.org
JobPosting JSON-LD, which most career sites and ATS pages embed for search engines;
such vacancies get the source "web" and an id made from the link.

Every link is checked before each request, redirects included (see `safe_url`), and
the page size is capped. A site that refuses us (403, 429, captcha) is not retried:
the user is asked to paste the vacancy text instead.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from zoneinfo import ZoneInfo

import httpx

from apply_pipeline.adapters.sources import happymonday, robota, workua
from apply_pipeline.adapters.sources.djinni import parse_djinni_page
from apply_pipeline.adapters.sources.dou import parse_dou_vacancy_page
from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.jsonld import find_job_postings, job_posting_to_vacancy
from apply_pipeline.adapters.sources.safe_url import (
    Resolver,
    UnsafeUrlError,
    check_public_url,
    system_resolver,
)
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import LinkProblem, LinkResult
from apply_pipeline.domain.transitions import Source

MISSING_STATUSES = frozenset({"HTTP 404", "HTTP 410"})
WEB_ID_LENGTH = 16
# A page without an offset in `datePosted` is read in Kyiv time: most users are there.
WEB_TIMEZONE = ZoneInfo("Europe/Kyiv")

DJINNI_PATH = re.compile(r"^/jobs/(\d+)-")
DOU_PATH = re.compile(r"^/companies/([^/]+)/vacancies/(\d+)/?$")
WORK_UA_PATH = re.compile(r"^/(?:ru/|en/)?jobs/(\d+)/?$")
ROBOTA_PATH = re.compile(r"/vacancy(\d+)/?$")
HAPPY_MONDAY_PATH = re.compile(r"^/jobs/(\d+)/?$")
REMOTE_OK_PATH = re.compile(r"^/remote-jobs/[^/]*?(\d+)/?$")

# The page and the URL it was finally read from -> the vacancy, or None.
Parser = Callable[[httpx.Response, str], Vacancy | None]


@dataclass(frozen=True, slots=True)
class _Route:
    fetch_url: str
    parse: Parser
    # Source and external id, known from the link alone; None for any other site,
    # whose id comes from the URL the page is finally read from.
    key: tuple[Source, str] | None = None


class LinkReader:
    """Implements `VacancyLinkReader` over the polite HTTP client."""

    def __init__(
        self,
        http: PoliteHttp,
        *,
        max_bytes: int,
        max_redirects: int,
        resolve: Resolver = system_resolver,
    ) -> None:
        if max_bytes < 1 or max_redirects < 0:
            raise ValueError("max_bytes must be positive and max_redirects not negative")
        self._http = http
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._resolve = resolve

    async def read(self, url: str) -> LinkResult:
        try:
            link = await check_public_url(url.strip(), self._resolve)
            route = route_link(link)
            response, final_url = await self._fetch(route.fetch_url)
        except UnsafeUrlError as error:
            return LinkResult.failed(LinkProblem.UNSUPPORTED_LINK, str(error))
        except SourceBlockedError as error:
            return LinkResult.failed(LinkProblem.BLOCKED, str(error))
        except SourceFetchError as error:
            problem = (
                LinkProblem.NOT_FOUND if error.reason in MISSING_STATUSES else LinkProblem.FAILED
            )
            return LinkResult.failed(problem, str(error))

        try:
            vacancy = route.parse(response, final_url)
        except ValueError:  # a JSON API that answered with something else
            vacancy = None
        if vacancy is None:
            return LinkResult.failed(LinkProblem.NO_VACANCY, f"{final_url}: no vacancy found")
        return LinkResult(vacancy=vacancy)

    def identify(self, url: str) -> tuple[Source, str] | None:
        # For any other site this is the id of the link as given; `read` uses the URL
        # after redirects, so a shortened link pasted as text gets a different id.
        try:
            link = httpx.URL(url.strip())
        except httpx.InvalidURL:
            return None
        if link.scheme not in ("http", "https") or not link.host:
            return None
        route = route_link(link)
        return route.key or (Source.WEB, web_external_id(_without_fragment(link)))

    async def _fetch(self, url: str) -> tuple[httpx.Response, str]:
        """GET, following redirects by hand so that every hop is checked first."""
        for _hop in range(self._max_redirects + 1):
            response = await self._http.get(url, max_bytes=self._max_bytes)
            if not response.is_redirect:
                return response, url
            location = response.headers.get("location", "")
            next_url = str(httpx.URL(url).join(location))
            await check_public_url(next_url, self._resolve)
            url = next_url
        raise SourceFetchError(url, f"more than {self._max_redirects} redirects")


def route_link(link: httpx.URL) -> _Route:
    """Pick how to read the link from its host; any unknown site is read as JSON-LD."""
    host = link.host.lower().removeprefix("www.")
    path = link.path

    if host == "djinni.co" and (match := DJINNI_PATH.match(path)):
        identifier = match.group(1)
        return _Route(_https(link), _djinni(identifier), (Source.DJINNI, identifier))
    if host == "jobs.dou.ua" and (match := DOU_PATH.match(path)):
        company, identifier = match.groups()
        canonical = f"https://jobs.dou.ua/companies/{company}/vacancies/{identifier}/"
        return _Route(
            canonical,
            lambda response, _url: parse_dou_vacancy_page(response.text, canonical),
            (Source.DOU, identifier),
        )
    if host == "work.ua" and (match := WORK_UA_PATH.match(path)):
        identifier = match.group(1)
        return _Route(
            workua.vacancy_url(identifier),
            lambda response, _url: workua.parse_workua_vacancy(response.text, identifier),
            (Source.WORK_UA, identifier),
        )
    if host == "robota.ua" and (match := ROBOTA_PATH.search(path)):
        identifier = match.group(1)
        return _Route(
            robota.vacancy_api_url(identifier),
            lambda response, _url: robota.parse_robota_vacancy(response.json()),
            (Source.ROBOTA_UA, identifier),
        )
    if host == "happymonday.ua" and (match := HAPPY_MONDAY_PATH.match(path)):
        identifier = match.group(1)
        return _Route(
            happymonday.vacancy_url(identifier),
            lambda response, _url: happymonday.parse_happymonday_vacancy(response.text, identifier),
            (Source.HAPPY_MONDAY, identifier),
        )
    if host == "remoteok.com" and (match := REMOTE_OK_PATH.match(path)):
        identifier = match.group(1)
        return _Route(
            _https(link), _json_ld(Source.REMOTE_OK, identifier), (Source.REMOTE_OK, identifier)
        )
    return _Route(_without_fragment(link), _json_ld(Source.WEB, None))


def web_external_id(url: str) -> str:
    """A stable id for a vacancy on any other site: the same link gives the same id."""
    return hashlib.sha256(url.encode()).hexdigest()[:WEB_ID_LENGTH]


def _https(link: httpx.URL) -> str:
    return str(link.copy_with(scheme="https", query=None, fragment=None))


def _without_fragment(link: httpx.URL) -> str:
    return str(link.copy_with(fragment=None))


def _djinni(identifier: str) -> Parser:
    def parse(response: httpx.Response, _url: str) -> Vacancy | None:
        vacancies, _skipped = parse_djinni_page(response.text)
        for vacancy in vacancies:
            if vacancy.external_id == identifier:
                return vacancy
        # A page with one vacancy is that vacancy, even if its JSON-LD id differs.
        return vacancies[0] if len(vacancies) == 1 else None

    return parse


def _json_ld(source: Source, identifier: str | None) -> Parser:
    def parse(response: httpx.Response, url: str) -> Vacancy | None:
        postings, _broken = find_job_postings(response.text)
        for posting in postings:
            vacancy = job_posting_to_vacancy(
                posting,
                source=source,
                external_id=identifier or web_external_id(url),
                url=url,
                default_timezone=UTC if source is Source.REMOTE_OK else WEB_TIMEZONE,
            )
            if vacancy is not None:
                return vacancy
        return None

    return parse
