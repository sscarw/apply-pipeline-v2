from datetime import UTC, datetime

import httpx
import pytest

from apply_pipeline.adapters.sources.happymonday import (
    HappyMondaySource,
    parse_happymonday_search,
    parse_happymonday_vacancy,
)
from apply_pipeline.domain.transitions import Source

from .conftest import fixture_text, polite_http

SEARCH = "https://happymonday.ua/jobs-search/python-django-developer"


def _search(*ids: int, next_page: int | None = None) -> str:
    cards = "".join(f"<div class=\"job_card\" data-post-id='{i}'></div>" for i in ids)
    link = f'<a href="{SEARCH}/page/{next_page}">{next_page}</a>' if next_page else ""
    return cards + link


def _plates(*plates: tuple[str, str]) -> str:
    spans = "".join(f'<span class="job_plate {kind}"> {text} </span>' for kind, text in plates)
    return f'<div class="mgbt30">{spans}</div>'


def _vacancy(
    *,
    title: str = "Junior Python Developer",
    company: str = "Acme",
    published: str = "2026-11-17T15:34:22+02:00",
    plates: str = _plates(("_jobremote", "В офісі"), ("_joblocation", "Львів")),
    description: str = "<p>Python і Django.</p>",
) -> str:
    return (
        f'<h1 class="js__post-title" itemprop="title">{title}</h1>{plates}'
        f'<div class="single-vacancy__text" itemprop="description">{description}'
        '<div class="single-vacancy__date"><b>Активна до: </b>18 грудня</div>'
        '<div id="need_login">Будь ласка, увійдіть</div>'
        f'<div class="hidden"><span itemprop="datePosted">{published}</span>'
        '<span itemprop="hiringOrganization" itemscope>'
        f'<span itemprop="name">{company}</span></span></div></div>'
    )


def test_real_category_page_gives_ids_and_next_page() -> None:
    ids, has_next = parse_happymonday_search(fixture_text("happymonday_list.html"), SEARCH, 1)

    assert ids == ["2127574", "2108194", "2140595"]
    assert has_next


def test_page_without_a_link_to_the_next_one_is_the_last() -> None:
    assert parse_happymonday_search(_search(1, 2, next_page=2), SEARCH, 2) == (["1", "2"], False)


def test_real_office_vacancy_is_parsed() -> None:
    vacancy = parse_happymonday_vacancy(fixture_text("happymonday_job_office.html"), "2113162")

    assert vacancy is not None
    assert vacancy.key == "happy_monday:2113162"
    assert vacancy.url == "https://happymonday.ua/jobs/2113162"
    assert vacancy.title == "Менеджер із закупівель до БО «Українська Освітня Платформа»"
    assert vacancy.company == "БО Українська Освітня Платформа"
    assert vacancy.location == "Львів"
    assert vacancy.salary_text is None
    assert vacancy.published_at == datetime(2026, 11, 17, 13, 34, 22, tzinfo=UTC)
    assert vacancy.description.startswith("БО «Українська Освітня Платформа»")
    assert vacancy.description.endswith(
        "Умови вакансії:\n- Рівень: middle\n- Англійська: Pre-Intermediate (A2), Intermediate (B1)"
    )
    assert "увійдіть" not in vacancy.description
    assert "FULL_TIME" not in vacancy.description


def test_real_vacancy_with_salary_is_parsed() -> None:
    vacancy = parse_happymonday_vacancy(fixture_text("happymonday_job_salary.html"), "2127185")

    assert vacancy is not None
    assert vacancy.company == "1 окремий медичний батальйон"
    assert vacancy.salary_text == "25000-50000 UAH/month"
    assert vacancy.location is None
    assert "- Англійська: Англійська необов'язкова" in vacancy.description
    assert "- Зайнятість: Повна зайнятість" in vacancy.description


@pytest.mark.parametrize(
    ("plates", "expected"),
    [
        (_plates(("_jobremote", "Віддалений")), "Remote"),
        (
            _plates(("_jobremote", "Гібридний"), ("_joblocation", "Київ, Львів")),
            "Hybrid, Київ, Львів",
        ),
        (_plates(("_jobremote", "В офісі"), ("_joblocation", "Одеса")), "Одеса"),
        ("", None),
    ],
    ids=["remote", "hybrid-cities", "office", "nothing"],
)
def test_location(plates: str, expected: str | None) -> None:
    vacancy = parse_happymonday_vacancy(_vacancy(plates=plates), "1")

    assert vacancy is not None
    assert vacancy.location == expected


def test_plate_with_a_line_break_stays_on_one_line() -> None:
    plates = '<div><span class="job_plate _joblocation"> Київ<br>\n(Ukraine) </span></div>'

    vacancy = parse_happymonday_vacancy(_vacancy(plates=plates), "1")

    assert vacancy is not None
    assert vacancy.location == "Київ (Ukraine)"


def test_city_falls_back_to_the_microdata_address() -> None:
    page = _vacancy(plates="") + '<span itemprop="addressLocality">Дніпро</span>'

    vacancy = parse_happymonday_vacancy(page, "1")

    assert vacancy is not None
    assert vacancy.location == "Дніпро"


@pytest.mark.parametrize(
    "page",
    [
        _vacancy(title=""),
        _vacancy(company=""),
        _vacancy(published="2026-11-17T15:34:22"),
        _vacancy(published="вчора"),
        _vacancy().replace('itemprop="description"', ""),
    ],
    ids=["no-title", "no-company", "no-offset", "bad-date", "no-description"],
)
def test_broken_vacancy_page_gives_none(page: str) -> None:
    assert parse_happymonday_vacancy(page, "1") is None


async def test_source_reads_category_pages_then_each_vacancy_once() -> None:
    other = "https://happymonday.ua/jobs-search/data-scientist"
    requested: list[str] = []
    pages = {
        SEARCH: _search(1, 2, next_page=2),
        f"{SEARCH}/page/2": _search(3),
        other: _search(2, 4),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url in pages:
            return httpx.Response(200, text=pages[url])
        return httpx.Response(200, text=_vacancy())

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH, other], max_pages=3)
    batch = await source.fetch()

    assert batch.source is Source.HAPPY_MONDAY
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2", "3", "4"]
    assert batch.is_healthy
    assert requested[3:] == [f"https://happymonday.ua/jobs/{i}" for i in (1, 2, 3, 4)]


async def test_source_stops_at_max_pages() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if "/jobs-search/" in url:
            return httpx.Response(200, text=_search(len(requested), next_page=len(requested) + 1))
        return httpx.Response(200, text=_vacancy())

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH], max_pages=1)
    batch = await source.fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert requested == [SEARCH, "https://happymonday.ua/jobs/1"]


async def test_missing_category_is_an_error_and_the_next_one_continues() -> None:
    other = "https://happymonday.ua/jobs-search/data-scientist"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == SEARCH:
            return httpx.Response(404)
        if url == other:
            return httpx.Response(200, text=_search(5))
        return httpx.Response(200, text=_vacancy())

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH, other], max_pages=1)
    batch = await source.fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["5"]
    assert len(batch.errors) == 1
    assert "HTTP 404" in batch.errors[0]


async def test_unreadable_vacancy_page_is_skipped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == SEARCH:
            return httpx.Response(200, text=_search(1))
        return httpx.Response(200, text="<html>new layout</html>")

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH], max_pages=1)
    batch = await source.fetch()

    assert batch.vacancies == ()
    assert batch.skipped == 1


async def test_refusal_stops_everything_and_keeps_what_was_read() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == SEARCH:
            return httpx.Response(200, text=_search(1, 2, 3))
        if url.endswith("/jobs/2"):
            return httpx.Response(429)
        return httpx.Response(200, text=_vacancy())

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH], max_pages=1)
    batch = await source.fetch()

    assert batch.blocked
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert not any(url.endswith("/jobs/3") for url in requested)


def test_max_pages_below_one_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_pages"):
        HappyMondaySource(
            polite_http(lambda request: httpx.Response(200)), search_urls=[], max_pages=0
        )


async def test_known_vacancies_are_only_reported_as_seen() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == SEARCH:
            return httpx.Response(200, text=_search(1, 2, 3))
        return httpx.Response(200, text=_vacancy())

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH], max_pages=1)
    batch = await source.fetch(known_ids=frozenset({"2", "9"}))

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "3"]
    assert batch.seen_ids == ("2",)
    assert "https://happymonday.ua/jobs/2" not in requested


async def test_blocked_batch_still_reports_what_was_seen() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == SEARCH:
            return httpx.Response(200, text=_search(1, 2))
        return httpx.Response(429)

    source = HappyMondaySource(polite_http(handler), search_urls=[SEARCH], max_pages=1)
    batch = await source.fetch(known_ids=frozenset({"1"}))

    assert batch.blocked
    assert batch.seen_ids == ("1",)
