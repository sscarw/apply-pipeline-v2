import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from apply_pipeline.adapters.sources.robota import (
    RobotaUaSource,
    parse_robota_search,
    parse_robota_vacancy,
)
from apply_pipeline.domain.transitions import Source

from .conftest import fixture_text, polite_http

SEARCH = "https://api.robota.ua/vacancy/search?keyWords=python&sortBy=Date"
DETAIL = "https://api.robota.ua/vacancy?id={id}"


def _search(*ids: int) -> dict[str, Any]:
    return {"start": 0, "count": 20, "total": len(ids), "documents": [{"id": i} for i in ids]}


def _detail(identifier: int = 1, **overrides: object) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": identifier,
        "notebookId": 42,
        "name": "Junior Python Developer",
        "companyName": "Acme",
        "cityName": "Львов",
        "date": "2026-12-05T11:01:00.033",
        "description": "<p>Python і FastAPI.</p>",
        "salary": 0,
        "salaryFrom": 0,
        "salaryTo": 0,
        "scheduleId": 1,
        "isActive": True,
    }
    data.update(overrides)
    return data


def test_real_search_gives_ids_in_order() -> None:
    data = json.loads(fixture_text("robota_search.json"))

    assert parse_robota_search(data) == ["11425743", "11375686", "11381691"]


@pytest.mark.parametrize("data", [{}, {"documents": None}, [], "oops"])
def test_unexpected_search_response_is_an_error(data: object) -> None:
    with pytest.raises(ValueError, match="search response"):
        parse_robota_search(data)


def test_real_vacancy_is_parsed() -> None:
    vacancy = parse_robota_vacancy(json.loads(fixture_text("robota_vacancy.json")))

    assert vacancy is not None
    assert vacancy.key == "robota_ua:11425743"
    assert vacancy.url == "https://robota.ua/company15469395/vacancy11425743"
    assert vacancy.title == "Data Engineer (Python, Snowflake, Azure)"
    assert vacancy.company == "NDA Recruitment"
    assert vacancy.location == "Київ"
    assert vacancy.salary_text is None
    assert vacancy.published_at == datetime(2026, 12, 5, 9, 1, 0, 33000, tzinfo=UTC)
    assert vacancy.description.startswith("Наш партнер — інноваційна технологічна компанія")
    assert "<" not in vacancy.description


@pytest.mark.parametrize(
    ("city", "schedule", "expected"),
    [
        ("Львов", 1, "Львів"),
        ("Другие страны", 1, "Інші країни"),
        ("Яготин", 1, "Яготин"),
        ("Киев", 3, "Remote, Київ"),
        ("", 3, "Remote"),
        (None, 1, None),
    ],
    ids=["mapped", "abroad", "unknown-kept", "remote", "remote-only", "none"],
)
def test_location(city: str | None, schedule: int, expected: str | None) -> None:
    vacancy = parse_robota_vacancy(_detail(cityName=city, scheduleId=schedule))

    assert vacancy is not None
    assert vacancy.location == expected


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        ({"salaryFrom": 25000, "salaryTo": 30000}, "25000-30000 UAH/month"),
        ({"salaryFrom": 25000}, "25000 UAH/month"),
        ({"salaryTo": 40000}, "40000 UAH/month"),
        ({"salary": 50000}, "50000 UAH/month"),
        ({"salaryFrom": None, "salaryTo": None}, None),
        ({}, None),
    ],
    ids=["range", "from", "to", "single", "nulls", "zeros"],
)
def test_salary_text(salary: dict[str, object], expected: str | None) -> None:
    vacancy = parse_robota_vacancy({**_detail(), **salary})

    assert vacancy is not None
    assert vacancy.salary_text == expected


def test_plain_text_description_is_kept() -> None:
    vacancy = parse_robota_vacancy(_detail(description="  Python і FastAPI  "))

    assert vacancy is not None
    assert vacancy.description == "Python і FastAPI"


@pytest.mark.parametrize(
    "data",
    [
        _detail(isActive=False),
        _detail(id="1"),
        _detail(companyName=""),
        _detail(date="вчора"),
        _detail(date=None),
        _detail(name=""),
        "not a dict",
    ],
    ids=["closed", "string-id", "no-company", "bad-date", "no-date", "no-title", "not-a-dict"],
)
def test_broken_vacancy_gives_none(data: object) -> None:
    assert parse_robota_vacancy(data) is None


def _handler(routes: dict[str, httpx.Response], requested: list[str]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url in routes:
            return routes[url]
        identifier = int(httpx.URL(url).params["id"])
        return httpx.Response(200, json=_detail(identifier))

    return handler


async def test_source_reads_searches_then_each_vacancy_once() -> None:
    other = "https://api.robota.ua/vacancy/search?keyWords=data+science&sortBy=Date"
    requested: list[str] = []
    routes = {
        f"{SEARCH}&page=0": httpx.Response(200, json=_search(1, 2)),
        f"{SEARCH}&page=1": httpx.Response(200, json=_search(3)),
        f"{other}&page=0": httpx.Response(200, json=_search(2, 4)),
        f"{other}&page=1": httpx.Response(200, json=_search()),
    }

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH, other], max_pages=2
    )
    batch = await source.fetch()

    assert batch.source is Source.ROBOTA_UA
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2", "3", "4"]
    assert batch.is_healthy
    assert requested[4:] == [DETAIL.format(id=i) for i in (1, 2, 3, 4)]


async def test_empty_search_page_ends_the_search() -> None:
    requested: list[str] = []
    routes = {f"{SEARCH}&page=0": httpx.Response(200, json=_search())}

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH], max_pages=3
    )
    batch = await source.fetch()

    assert requested == [f"{SEARCH}&page=0"]
    assert batch.vacancies == ()


async def test_broken_search_response_is_an_error() -> None:
    requested: list[str] = []
    routes = {f"{SEARCH}&page=0": httpx.Response(200, text="<html>maintenance</html>")}

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH], max_pages=2
    )
    batch = await source.fetch()

    assert batch.vacancies == ()
    assert len(batch.errors) == 1
    assert requested == [f"{SEARCH}&page=0"]


async def test_failed_detail_is_an_error_and_the_rest_continue() -> None:
    requested: list[str] = []
    routes = {
        f"{SEARCH}&page=0": httpx.Response(200, json=_search(1, 2, 3)),
        DETAIL.format(id=1): httpx.Response(404),
        DETAIL.format(id=2): httpx.Response(200, text="not json"),
    }

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH], max_pages=1
    )
    batch = await source.fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["3"]
    assert len(batch.errors) == 2
    assert not batch.blocked


async def test_closed_vacancy_is_skipped() -> None:
    requested: list[str] = []
    routes = {
        f"{SEARCH}&page=0": httpx.Response(200, json=_search(1)),
        DETAIL.format(id=1): httpx.Response(200, json=_detail(1, isActive=False)),
    }

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH], max_pages=1
    )
    batch = await source.fetch()

    assert batch.vacancies == ()
    assert batch.skipped == 1


async def test_challenge_stops_everything_and_keeps_what_was_read() -> None:
    requested: list[str] = []
    routes = {
        f"{SEARCH}&page=0": httpx.Response(200, json=_search(1, 2, 3)),
        DETAIL.format(id=2): httpx.Response(
            403, headers={"cf-mitigated": "challenge"}, text="Just a moment..."
        ),
    }

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH], max_pages=1
    )
    batch = await source.fetch()

    assert batch.blocked
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert DETAIL.format(id=3) not in requested
    assert "captcha challenge" in batch.errors[-1]


def test_max_pages_below_one_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_pages"):
        RobotaUaSource(
            polite_http(lambda request: httpx.Response(200)), search_urls=[], max_pages=0
        )


async def test_known_vacancies_are_only_reported_as_seen() -> None:
    requested: list[str] = []
    routes = {f"{SEARCH}&page=0": httpx.Response(200, json=_search(1, 2))}

    source = RobotaUaSource(
        polite_http(_handler(routes, requested)), search_urls=[SEARCH], max_pages=1
    )
    batch = await source.fetch(known_ids=frozenset({"2"}))

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert batch.seen_ids == ("2",)
    assert requested == [f"{SEARCH}&page=0", DETAIL.format(id=1)]
