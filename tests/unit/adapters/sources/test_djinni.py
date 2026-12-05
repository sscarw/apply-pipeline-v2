import json
from datetime import UTC, datetime

import httpx
import pytest

from apply_pipeline.adapters.sources.djinni import DjinniSource, parse_djinni_page
from apply_pipeline.domain.transitions import Source

from .conftest import fixture_text, polite_http

SEARCH = "https://djinni.co/jobs/?primary_keyword=Python&exp_level=no_exp&exp_level=1y"


def _page(*postings: dict[str, object]) -> str:
    return f'<script type="application/ld+json">{json.dumps(list(postings))}</script>'


def _posting(identifier: int = 1, **overrides: object) -> dict[str, object]:
    posting: dict[str, object] = {
        "@type": "JobPosting",
        "identifier": identifier,
        "url": f"https://djinni.co/jobs/{identifier}-python/",
        "title": "Junior Python Developer",
        "description": "Python і FastAPI.",
        "datePosted": "2026-12-04T13:17:46.165699",
        "hiringOrganization": {"@type": "Organization", "name": "Acme"},
    }
    posting.update(overrides)
    return posting


def test_real_page_is_parsed() -> None:
    vacancies, skipped = parse_djinni_page(fixture_text("djinni_page.html"))

    assert skipped == 0
    assert [vacancy.key for vacancy in vacancies] == [
        "djinni:861116",
        "djinni:805819",
        "djinni:860368",
    ]
    remote, offices, kyiv = vacancies
    assert remote.company == "GT Protocol"
    assert remote.location == "Remote, Europe"
    assert remote.salary_text is None
    assert offices.location == "Івано-Франківськ, Київ, Луцьк, Львів"
    assert offices.salary_text == "1000-2000 USD/month"
    assert kyiv.location == "Київ, UKR"
    assert remote.url == "https://djinni.co/jobs/861116-junior-python-developer-crypto-background/"
    assert "AI-powered automated trading platform" in remote.description


def test_date_without_offset_is_kyiv_time() -> None:
    [vacancy], _ = parse_djinni_page(_page(_posting(datePosted="2026-12-04T13:17:46")))

    assert vacancy.published_at == datetime(2026, 12, 4, 11, 17, 46, tzinfo=UTC)


def test_external_id_is_the_numeric_identifier() -> None:
    [vacancy], _ = parse_djinni_page(_page(_posting(861116)))

    assert vacancy.external_id == "861116"


def test_html_description_becomes_text() -> None:
    [vacancy], _ = parse_djinni_page(
        _page(_posting(description="<p>Python</p><ul><li>SQL</li></ul>"))
    )

    assert vacancy.description == "Python\n\n- SQL"


@pytest.mark.parametrize(
    "broken",
    [
        {"hiringOrganization": None},
        {"hiringOrganization": {"name": ""}},
        {"identifier": None},
        {"datePosted": "вчора"},
        {"datePosted": None},
        {"url": "djinni.co/jobs/1/"},
        {"title": ""},
    ],
    ids=["no-company", "empty-company", "no-id", "bad-date", "no-date", "bad-url", "no-title"],
)
def test_broken_posting_is_skipped(broken: dict[str, object]) -> None:
    vacancies, skipped = parse_djinni_page(_page(_posting(1), {**_posting(2), **broken}))

    assert [vacancy.external_id for vacancy in vacancies] == ["1"]
    assert skipped == 1


def test_broken_json_is_skipped() -> None:
    html = '<script type="application/ld+json">{not json</script>' + _page(_posting())

    vacancies, skipped = parse_djinni_page(html)

    assert len(vacancies) == 1
    assert skipped == 1


def test_other_json_ld_types_are_ignored() -> None:
    html = _page({"@type": "Organization", "name": "Djinni"}, _posting())

    vacancies, skipped = parse_djinni_page(html)

    assert len(vacancies) == 1
    assert skipped == 0


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        (
            {"currency": "USD", "value": {"minValue": 500, "maxValue": 800, "unitText": "MONTH"}},
            "500-800 USD/month",
        ),
        ({"currency": "USD", "value": {"minValue": 1500}}, "1500 USD"),
        ({"currency": "EUR", "value": {"maxValue": 2500.0, "unitText": "MONTH"}}, "2500 EUR/month"),
        ({"currency": "USD", "value": {}}, None),
    ],
    ids=["range", "only-min", "only-max-float", "empty"],
)
def test_salary_text(salary: dict[str, object], expected: str | None) -> None:
    [vacancy], _ = parse_djinni_page(_page(_posting(baseSalary=salary)))

    assert vacancy.salary_text == expected


async def test_source_reads_pages_until_a_redirect() -> None:
    requested: list[str] = []
    pages = {
        SEARCH: _page(_posting(1), _posting(2)),
        f"{SEARCH}&page=2": _page(_posting(3)),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url in pages:
            return httpx.Response(200, text=pages[url])
        return httpx.Response(302, headers={"location": SEARCH})

    batch = await DjinniSource(polite_http(handler), search_urls=[SEARCH], max_pages=5).fetch()

    assert batch.source is Source.DJINNI
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2", "3"]
    assert batch.errors == ()
    assert batch.is_healthy
    assert requested == [SEARCH, f"{SEARCH}&page=2", f"{SEARCH}&page=3"]


async def test_source_stops_at_max_pages() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text=_page(_posting(len(requested))))

    batch = await DjinniSource(polite_http(handler), search_urls=[SEARCH], max_pages=2).fetch()

    assert len(requested) == 2
    assert len(batch.vacancies) == 2


async def test_same_vacancy_in_two_searches_is_kept_once() -> None:
    other = "https://djinni.co/jobs/?primary_keyword=ML+AI"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_page(_posting(7)))

    batch = await DjinniSource(
        polite_http(handler), search_urls=[SEARCH, other], max_pages=1
    ).fetch()

    assert [vacancy.key for vacancy in batch.vacancies] == ["djinni:7"]


async def test_refusal_stops_everything_and_keeps_what_was_read() -> None:
    other = "https://djinni.co/jobs/?primary_keyword=ML+AI"
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if len(requested) == 1:
            return httpx.Response(200, text=_page(_posting(1)))
        return httpx.Response(429)

    source = DjinniSource(polite_http(handler), search_urls=[SEARCH, other], max_pages=3)
    batch = await source.fetch()

    assert batch.blocked
    assert not batch.is_healthy
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert len(requested) == 2
    assert "HTTP 429" in batch.errors[-1]


async def test_failed_search_does_not_stop_the_next_one() -> None:
    other = "https://djinni.co/jobs/?primary_keyword=ML+AI"

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == SEARCH:
            return httpx.Response(500)
        return httpx.Response(200, text=_page(_posting(9)))

    batch = await DjinniSource(
        polite_http(handler), search_urls=[SEARCH, other], max_pages=1
    ).fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["9"]
    assert len(batch.errors) == 1
    assert not batch.blocked


def test_max_pages_below_one_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_pages"):
        DjinniSource(polite_http(lambda request: httpx.Response(200)), search_urls=[], max_pages=0)
