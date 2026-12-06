import json
from typing import Any

import httpx
import pytest

from apply_pipeline.adapters.sources.link import LinkReader, web_external_id
from apply_pipeline.domain.sources import LinkProblem, LinkResult
from apply_pipeline.domain.transitions import Source

from .conftest import FakeResolver, Handler, fixture_text, polite_http

PUBLIC = "93.184.215.14"


def _job_page(**fields: Any) -> str:
    posting: dict[str, Any] = {
        "@type": "JobPosting",
        "title": "Junior Python Developer",
        "hiringOrganization": {"name": "Acme"},
        "datePosted": "2026-12-01T10:00:00+00:00",
        "description": "Python",
    }
    posting.update(fields)
    return f'<script type="application/ld+json">{json.dumps(posting)}</script>'


class Site:
    """Fake web: URL -> response, and the list of URLs that were requested."""

    def __init__(self, pages: dict[str, httpx.Response]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requested.append(url)
        return self.pages.get(url, httpx.Response(404))


def _reader(handler: Handler, resolver: FakeResolver | None = None) -> LinkReader:
    return LinkReader(
        polite_http(handler),
        max_bytes=10_000_000,
        max_redirects=2,
        resolve=resolver or FakeResolver(PUBLIC),
    )


def _ok(text: str) -> httpx.Response:
    return httpx.Response(200, text=text)


async def _read(pages: dict[str, httpx.Response], link: str) -> tuple[LinkResult, Site]:
    site = Site(pages)
    return await _reader(site).read(link), site


async def test_djinni_link_picks_the_vacancy_with_its_id() -> None:
    url = "https://djinni.co/jobs/777-junior-python/"
    page = _job_page(identifier=111, url="https://djinni.co/jobs/111-other/") + _job_page(
        identifier=777, url=url
    )

    result, site = await _read({url: _ok(page)}, url + "?utm_source=telegram#apply")

    assert result.vacancy is not None
    assert result.vacancy.key == "djinni:777"
    assert site.requested == [url]


async def test_djinni_page_with_other_vacancies_only_has_no_vacancy() -> None:
    url = "https://djinni.co/jobs/777-junior-python/"
    page = _job_page(identifier=1, url="https://djinni.co/jobs/1/") + _job_page(
        identifier=2, url="https://djinni.co/jobs/2/"
    )

    result, _site = await _read({url: _ok(page)}, url)

    assert result.problem is LinkProblem.NO_VACANCY


async def test_dou_link_is_read_from_the_canonical_page() -> None:
    canonical = "https://jobs.dou.ua/companies/honeycomb-software/vacancies/381652/"

    result, site = await _read(
        {canonical: _ok(fixture_text("dou_vacancy.html"))},
        "https://jobs.dou.ua/companies/honeycomb-software/vacancies/381652?from=list",
    )

    assert result.vacancy is not None
    assert result.vacancy.key == "dou:381652"
    assert site.requested == [canonical]


async def test_work_ua_link_in_another_language_reads_the_main_page() -> None:
    page = "https://www.work.ua/jobs/8719918/"

    result, site = await _read(
        {page: _ok(fixture_text("workua_job_office.html"))}, "https://work.ua/ru/jobs/8719918/"
    )

    assert result.vacancy is not None
    assert result.vacancy.key == "work_ua:8719918"
    assert site.requested == [page]


async def test_robota_link_is_read_through_the_api() -> None:
    api = "https://api.robota.ua/vacancy?id=11425743"

    result, site = await _read(
        {api: _ok(fixture_text("robota_vacancy.json"))},
        "https://robota.ua/company15469395/vacancy11425743",
    )

    assert result.vacancy is not None
    assert result.vacancy.key == "robota_ua:11425743"
    assert site.requested == [api]


async def test_happy_monday_link() -> None:
    page = "https://happymonday.ua/jobs/2113162"

    result, _site = await _read({page: _ok(fixture_text("happymonday_job_office.html"))}, page)

    assert result.vacancy is not None
    assert result.vacancy.key == "happy_monday:2113162"


async def test_remote_ok_link_keeps_the_remote_ok_id() -> None:
    page = "https://remoteok.com/remote-jobs/remote-python-developer-acme-1129394"

    result, _site = await _read({page: _ok(_job_page())}, page)

    assert result.vacancy is not None
    assert result.vacancy.key == "remote_ok:1129394"
    assert result.vacancy.url == page


async def test_any_other_site_is_read_from_json_ld() -> None:
    page = "https://careers.example.com/jobs/42?lang=uk"

    result, _site = await _read({page: _ok(_job_page())}, f"  {page}#apply ")

    assert result.vacancy is not None
    assert result.vacancy.source is Source.WEB
    assert result.vacancy.external_id == web_external_id(page)
    assert result.vacancy.url == page


async def test_redirect_is_followed_and_the_final_page_names_the_vacancy() -> None:
    start = "https://short.example.com/x"
    final = "https://careers.example.com/jobs/42"

    result, site = await _read(
        {start: httpx.Response(301, headers={"location": final}), final: _ok(_job_page())}, start
    )

    assert result.vacancy is not None
    assert result.vacancy.url == final
    assert site.requested == [start, final]


async def test_relative_redirect_is_resolved() -> None:
    start = "https://careers.example.com/j/42"
    final = "https://careers.example.com/jobs/42"

    result, _site = await _read(
        {start: httpx.Response(302, headers={"location": "/jobs/42"}), final: _ok(_job_page())},
        start,
    )

    assert result.vacancy is not None


async def test_redirect_to_a_private_address_is_not_followed() -> None:
    start = "https://short.example.com/x"
    site = Site({start: httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})})

    result = await _reader(site).read(start)

    assert result.problem is LinkProblem.UNSUPPORTED_LINK
    assert site.requested == [start]


async def test_too_many_redirects_fail() -> None:
    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": f"{request.url}x"})

    result = await _reader(loop).read("https://loop.example.com/a")

    assert result.problem is LinkProblem.FAILED
    assert "redirects" in result.detail


async def test_private_link_is_refused_without_a_request() -> None:
    site = Site({})

    result = await _reader(site, FakeResolver("10.0.0.7")).read("https://intranet.example.com/")

    assert result.problem is LinkProblem.UNSUPPORTED_LINK
    assert site.requested == []


@pytest.mark.parametrize(
    ("response", "problem"),
    [
        (httpx.Response(404), LinkProblem.NOT_FOUND),
        (httpx.Response(410), LinkProblem.NOT_FOUND),
        (httpx.Response(403), LinkProblem.BLOCKED),
        (httpx.Response(429), LinkProblem.BLOCKED),
        (httpx.Response(200, headers={"cf-mitigated": "challenge"}), LinkProblem.BLOCKED),
        (httpx.Response(503), LinkProblem.FAILED),
        (httpx.Response(400), LinkProblem.FAILED),
        (_ok("<html>no structured data</html>"), LinkProblem.NO_VACANCY),
        (_ok(_job_page(hiringOrganization=None)), LinkProblem.NO_VACANCY),
    ],
    ids=[
        "gone",
        "removed",
        "refused",
        "rate-limited",
        "captcha",
        "server-error",
        "bad-request",
        "no-json-ld",
        "incomplete-json-ld",
    ],
)
async def test_problems(response: httpx.Response, problem: LinkProblem) -> None:
    result = await _reader(lambda request: response).read("https://careers.example.com/jobs/1")

    assert result.problem is problem
    assert result.vacancy is None


async def test_robota_api_answering_html_has_no_vacancy() -> None:
    api = "https://api.robota.ua/vacancy?id=5"

    result, _site = await _read(
        {api: _ok("<html>maintenance</html>")}, "https://robota.ua/vacancy5"
    )

    assert result.problem is LinkProblem.NO_VACANCY


async def test_page_over_the_size_limit_fails() -> None:
    reader = LinkReader(
        polite_http(lambda request: _ok("x" * 100)),
        max_bytes=10,
        max_redirects=0,
        resolve=FakeResolver(PUBLIC),
    )

    result = await reader.read("https://careers.example.com/jobs/1")

    assert result.problem is LinkProblem.FAILED
    assert "larger than 10 bytes" in result.detail


def test_web_external_id_is_stable_and_short() -> None:
    first = web_external_id("https://careers.example.com/jobs/42")

    assert first == web_external_id("https://careers.example.com/jobs/42")
    assert first != web_external_id("https://careers.example.com/jobs/43")
    assert len(first) == 16


@pytest.mark.parametrize(("max_bytes", "max_redirects"), [(0, 1), (1, -1)])
def test_bad_limits_are_rejected(max_bytes: int, max_redirects: int) -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        LinkReader(
            polite_http(lambda request: _ok("")), max_bytes=max_bytes, max_redirects=max_redirects
        )


@pytest.mark.parametrize(
    ("link", "key"),
    [
        ("https://djinni.co/jobs/777-junior-python/", (Source.DJINNI, "777")),
        (
            "https://jobs.dou.ua/companies/acme/vacancies/381652/?from=list",
            (Source.DOU, "381652"),
        ),
        ("https://work.ua/ru/jobs/8719918/", (Source.WORK_UA, "8719918")),
        ("https://robota.ua/company1/vacancy11425743", (Source.ROBOTA_UA, "11425743")),
        ("https://happymonday.ua/jobs/2113162", (Source.HAPPY_MONDAY, "2113162")),
        (
            "https://remoteok.com/remote-jobs/remote-python-developer-acme-1129394",
            (Source.REMOTE_OK, "1129394"),
        ),
    ],
)
def test_identify_known_sites_from_the_link_alone(link: str, key: tuple[Source, str]) -> None:
    reader = _reader(Site({}))

    assert reader.identify(link) == key


def test_identify_any_other_site_by_its_link_without_the_fragment() -> None:
    reader = _reader(Site({}))
    link = "https://careers.example.com/jobs/42"

    assert reader.identify(f"  {link}#apply ") == (Source.WEB, web_external_id(link))


@pytest.mark.parametrize("link", ["ftp://example.com/jobs/1", "not a link", "https://[::1/"])
def test_identify_rejects_what_is_not_a_web_link(link: str) -> None:
    assert _reader(Site({})).identify(link) is None
