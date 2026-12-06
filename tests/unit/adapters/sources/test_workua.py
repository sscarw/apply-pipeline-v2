from datetime import UTC, datetime

import httpx
import pytest

from apply_pipeline.adapters.sources.workua import (
    WorkUaSource,
    parse_workua_search,
    parse_workua_vacancy,
)
from apply_pipeline.domain.transitions import Source

from .conftest import fixture_text, polite_http

SEARCH = "https://www.work.ua/jobs-python/"
NEXT_LINK = '<a class="link-icon" href="/jobs-python/?page=2"><span>Наступна</span></a>'


def _search(*ids: int, has_next: bool = False) -> str:
    cards = "".join(f'<h2><a href="/jobs/{external_id}/">Job</a></h2>' for external_id in ids)
    return cards + (NEXT_LINK if has_next else "")


def _vacancy(
    *,
    title: str = "Junior Python Developer",
    company: str = "Acme",
    published: str = "2026-12-05 15:40:06",
    salary: str | None = "20&#8239;000&thinsp;–&thinsp;30&#8239;000 грн",
    address: str | None = "Львів, вулиця Городоцька",
    place: str | None = None,
    description: str = "<p>Python і FastAPI.</p>",
) -> str:
    lines = [f'<time datetime="{published}">5 грудня</time>', f'<h1 id="h1-name">{title}</h1>']
    if salary is not None:
        lines.append(
            f'<li><span title="Зарплата"></span><span class="strong-500">{salary}</span></li>'
        )
    lines.append(
        '<li><span title="Дані про компанію"></span>'
        f'<a href="/jobs/by-company/1/"><span class="strong-500">{company}</span></a></li>'
    )
    if place is not None:
        lines.append(f'<li><span title="Місце роботи"></span> {place} </li>')
    if address is not None:
        lines.append(f'<li><span title="Адреса роботи"></span> {address}</li>')
    lines.append(f'<div id="job-description">{description}</div>')
    return "\n".join(lines)


def test_real_search_page_gives_ids_and_next_page() -> None:
    ids, has_next = parse_workua_search(fixture_text("workua_list.html"))

    assert ids == ["8719918", "8519785", "8697289"]
    assert has_next


def test_last_search_page_has_no_next() -> None:
    assert parse_workua_search(_search(1, 2)) == (["1", "2"], False)


def test_real_office_vacancy_is_parsed() -> None:
    vacancy = parse_workua_vacancy(fixture_text("workua_job_office.html"), "8719918")

    assert vacancy is not None
    assert vacancy.key == "work_ua:8719918"
    assert vacancy.url == "https://www.work.ua/jobs/8719918/"
    assert vacancy.title == "Backend Developer (Python)"
    assert vacancy.company == "Центр управління розвідкою Командування об'єднаних сил"
    assert vacancy.location == "Харків"
    assert vacancy.salary_text == "30000-80000 UAH/month"
    assert vacancy.published_at == datetime(2026, 12, 5, 13, 40, 6, tzinfo=UTC)
    assert vacancy.description.startswith("Огляд")
    assert "Ключові вимоги:\n- Досвід роботи від 2 років." in vacancy.description
    assert "Навички: Користувач ОС Linux, SQL, Git, Python" in vacancy.description


def test_real_remote_vacancy_is_parsed() -> None:
    vacancy = parse_workua_vacancy(fixture_text("workua_job_remote.html"), "8780932")

    assert vacancy is not None
    assert vacancy.title == "Middle Python Developer (FastAPI, AWS)"
    assert vacancy.company == "Come Back Agency"
    assert vacancy.location == "Remote"
    assert "- Англійська — просунутий" in vacancy.description


def test_city_is_taken_from_the_address() -> None:
    vacancy = parse_workua_vacancy(_vacancy(), "1")

    assert vacancy is not None
    assert vacancy.location == "Львів"


def test_remote_work_with_an_office_city() -> None:
    vacancy = parse_workua_vacancy(_vacancy(place="Дистанційна робота", address="Київ"), "1")

    assert vacancy is not None
    assert vacancy.location == "Remote, Київ"


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        ("20&#8239;000&thinsp;–&thinsp;30&#8239;000 грн", "20000-30000 UAH/month"),
        ("25&#8239;000 грн", "25000 UAH/month"),
        ("1500 $", "1500 USD/month"),
        ("за домовленістю", "за домовленістю"),
        (None, None),
    ],
    ids=["range", "single", "dollars", "unreadable-kept", "none"],
)
def test_salary_text(salary: str | None, expected: str | None) -> None:
    vacancy = parse_workua_vacancy(_vacancy(salary=salary), "1")

    assert vacancy is not None
    assert vacancy.salary_text == expected


@pytest.mark.parametrize(
    "page",
    [
        _vacancy(title=""),
        _vacancy(company=""),
        _vacancy(published="вчора"),
        _vacancy().replace('id="job-description"', 'id="other"'),
        _vacancy().replace('<h1 id="h1-name">', "<h1>"),
    ],
    ids=["no-title", "no-company", "bad-date", "no-description", "no-h1"],
)
def test_broken_vacancy_page_gives_none(page: str) -> None:
    assert parse_workua_vacancy(page, "1") is None


async def test_source_reads_search_pages_then_each_vacancy_once() -> None:
    other = "https://www.work.ua/jobs-data+science/"
    requested: list[str] = []
    pages = {
        SEARCH: _search(1, 2, has_next=True),
        f"{SEARCH}?page=2": _search(3),
        other: _search(2, 4),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url in pages:
            return httpx.Response(200, text=pages[url])
        return httpx.Response(200, text=_vacancy(title=f"Job {url}"))

    source = WorkUaSource(polite_http(handler), search_urls=[SEARCH, other], max_pages=3)
    batch = await source.fetch()

    assert batch.source is Source.WORK_UA
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2", "3", "4"]
    assert batch.is_healthy
    assert requested == [
        SEARCH,
        f"{SEARCH}?page=2",
        other,
        "https://www.work.ua/jobs/1/",
        "https://www.work.ua/jobs/2/",
        "https://www.work.ua/jobs/3/",
        "https://www.work.ua/jobs/4/",
    ]


async def test_source_stops_at_max_pages() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if "/jobs-python/" in url:
            return httpx.Response(200, text=_search(len(requested), has_next=True))
        return httpx.Response(200, text=_vacancy())

    batch = await WorkUaSource(polite_http(handler), search_urls=[SEARCH], max_pages=2).fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2"]


async def test_closed_vacancy_is_an_error_and_the_rest_continue() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == SEARCH:
            return httpx.Response(200, text=_search(1, 2))
        if url.endswith("/jobs/1/"):
            return httpx.Response(404)
        return httpx.Response(200, text=_vacancy())

    batch = await WorkUaSource(polite_http(handler), search_urls=[SEARCH], max_pages=1).fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["2"]
    assert len(batch.errors) == 1
    assert "HTTP 404" in batch.errors[0]
    assert not batch.blocked


async def test_unreadable_vacancy_page_is_skipped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == SEARCH:
            return httpx.Response(200, text=_search(1))
        return httpx.Response(200, text="<html>changed layout</html>")

    batch = await WorkUaSource(polite_http(handler), search_urls=[SEARCH], max_pages=1).fetch()

    assert batch.vacancies == ()
    assert batch.skipped == 1
    assert not batch.is_healthy


async def test_refusal_stops_everything_and_keeps_what_was_read() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == SEARCH:
            return httpx.Response(200, text=_search(1, 2, 3))
        if url.endswith("/jobs/2/"):
            return httpx.Response(403)
        return httpx.Response(200, text=_vacancy())

    batch = await WorkUaSource(polite_http(handler), search_urls=[SEARCH], max_pages=1).fetch()

    assert batch.blocked
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert not any(url.endswith("/jobs/3/") for url in requested)
    assert "HTTP 403" in batch.errors[-1]


def test_max_pages_below_one_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_pages"):
        WorkUaSource(polite_http(lambda request: httpx.Response(200)), search_urls=[], max_pages=0)


async def test_known_vacancies_are_only_reported_as_seen() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == SEARCH:
            return httpx.Response(200, text=_search(1, 2))
        return httpx.Response(200, text=_vacancy())

    source = WorkUaSource(polite_http(handler), search_urls=[SEARCH], max_pages=1)
    batch = await source.fetch(known_ids=frozenset({"1"}))

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["2"]
    assert batch.seen_ids == ("1",)
    assert requested == [SEARCH, "https://www.work.ua/jobs/2/"]
