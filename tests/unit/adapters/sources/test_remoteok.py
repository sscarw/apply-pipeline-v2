import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from apply_pipeline.adapters.sources.remoteok import (
    RemoteOkSource,
    parse_remoteok_feed,
    repair_double_encoding,
)
from apply_pipeline.domain.transitions import Source

from .conftest import fixture_text, polite_http

API = "https://remoteok.com/api"
LEGAL = {"last_updated": 1796485204, "legal": "API Terms of Service: link back..."}


def _job(identifier: int = 1, **overrides: object) -> dict[str, Any]:
    job: dict[str, Any] = {
        "id": str(identifier),
        "date": "2026-12-04T15:40:08+00:00",
        "company": "Acme",
        "position": "Junior Python Developer",
        "tags": ["python", "dev"],
        "description": "<p>Python and FastAPI.</p>",
        "location": "Europe",
        "salary_min": 0,
        "salary_max": 0,
        "url": f"https://remoteOK.com/remote-jobs/remote-junior-python-developer-acme-{identifier}",
    }
    job.update(overrides)
    return job


def test_real_feed_is_parsed_and_the_terms_item_ignored() -> None:
    vacancies, skipped = parse_remoteok_feed(json.loads(fixture_text("remoteok_api.json")))

    assert skipped == 0
    assert [vacancy.key for vacancy in vacancies] == [
        "remote_ok:1138580",
        "remote_ok:1138566",
        "remote_ok:1138561",
    ]
    us_only, with_salary, europe = vacancies
    assert us_only.location == "Remote, US Only"
    assert us_only.salary_text is None
    assert us_only.url.startswith("https://remoteOK.com/remote-jobs/")
    assert us_only.published_at == datetime(2026, 12, 4, 15, 40, 8, tzinfo=UTC)
    assert with_salary.salary_text == "90000-150000 USD/year"
    assert europe.company == "EverAI"
    assert "🚀 EverAI — Building the Future of AI Companionship" in europe.description


def test_double_encoded_text_is_repaired() -> None:
    assert repair_double_encoding("EverAI â\x80\x94 AI") == "EverAI — AI"


@pytest.mark.parametrize("text", ["café", "Київ", "plain ascii"])
def test_normal_text_is_kept(text: str) -> None:
    assert repair_double_encoding(text) == text


def test_tags_keep_only_matching_vacancies() -> None:
    data = [LEGAL, _job(1, tags=["Python"]), _job(2, tags=["sales"]), _job(3, tags=[])]

    vacancies, skipped = parse_remoteok_feed(data, tags=["python", "ai"])

    assert [vacancy.external_id for vacancy in vacancies] == ["1"]
    assert skipped == 0


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        ({"salary_min": 40000, "salary_max": 60000}, "40000-60000 USD/year"),
        ({"salary_min": 40000}, "40000 USD/year"),
        ({"salary_min": 50000, "salary_max": 50000}, "50000 USD/year"),
        ({"salary_min": None, "salary_max": 0}, None),
    ],
    ids=["range", "only-min", "same", "none"],
)
def test_salary_text(salary: dict[str, object], expected: str | None) -> None:
    [vacancy], _ = parse_remoteok_feed([{**_job(), **salary}])

    assert vacancy.salary_text == expected


def test_empty_location_is_just_remote() -> None:
    [vacancy], _ = parse_remoteok_feed([_job(location="")])

    assert vacancy.location == "Remote"


@pytest.mark.parametrize(
    "broken",
    [
        {"id": None},
        {"date": "2026-12-04T15:40:08"},
        {"date": None},
        {"company": ""},
        {"position": ""},
        {"url": "remoteok.com/1"},
    ],
    ids=["no-id", "no-offset", "no-date", "no-company", "no-title", "bad-url"],
)
def test_broken_vacancy_is_skipped(broken: dict[str, object]) -> None:
    vacancies, skipped = parse_remoteok_feed([LEGAL, _job(1), {**_job(2), **broken}])

    assert [vacancy.external_id for vacancy in vacancies] == ["1"]
    assert skipped == 1


@pytest.mark.parametrize("data", [{}, "oops", None])
def test_unexpected_response_is_an_error(data: object) -> None:
    with pytest.raises(ValueError, match="Remote OK feed"):
        parse_remoteok_feed(data)


async def test_source_makes_one_request() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, json=[LEGAL, _job(1), _job(2), _job(1)])

    batch = await RemoteOkSource(polite_http(handler), api_url=API).fetch()

    assert requested == [API]
    assert batch.source is Source.REMOTE_OK
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2"]
    assert batch.is_healthy


@pytest.mark.parametrize(
    ("response", "blocked"),
    [
        (httpx.Response(403), True),
        (httpx.Response(404), False),
        (httpx.Response(200, text="<html>down</html>"), False),
        (httpx.Response(200, json={"error": "x"}), False),
    ],
    ids=["refused", "missing", "not-json", "not-a-list"],
)
async def test_failures_give_an_unhealthy_batch(response: httpx.Response, blocked: bool) -> None:
    batch = await RemoteOkSource(polite_http(lambda request: response), api_url=API).fetch()

    assert batch.vacancies == ()
    assert batch.blocked is blocked
    assert len(batch.errors) == 1
    assert not batch.is_healthy
