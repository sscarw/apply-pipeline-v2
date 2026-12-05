import json
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from apply_pipeline.adapters.sources.jsonld import find_job_postings, job_posting_to_vacancy
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.transitions import Source

KYIV = ZoneInfo("Europe/Kyiv")


def _script(data: object, attributes: str = "") -> str:
    return f'<script{attributes} type="application/ld+json">{json.dumps(data)}</script>'


def _posting(**fields: Any) -> dict[str, Any]:
    posting: dict[str, Any] = {
        "@type": "JobPosting",
        "title": "Junior Python Developer",
        "hiringOrganization": {"@type": "Organization", "name": "Acme"},
        "datePosted": "2026-12-01T10:00:00+00:00",
        "description": "<p>Python і <b>FastAPI</b>.</p>",
    }
    posting.update(fields)
    return posting


def _vacancy(posting: dict[str, Any]) -> Vacancy | None:
    return job_posting_to_vacancy(
        posting,
        source=Source.WEB,
        external_id="abc",
        url="https://jobs.example.com/1",
        default_timezone=KYIV,
    )


@pytest.mark.parametrize(
    "page",
    [
        _script(_posting()),
        _script(_posting(), ' id="job" data-nscript="beforeInteractive"'),
        _script([{"@type": "Organization"}, _posting()]),
        _script({"@context": "https://schema.org", "@graph": [{"@type": "WebPage"}, _posting()]}),
        _script(_posting(**{"@type": ["JobPosting", "Thing"]})),
    ],
    ids=["plain", "extra-attributes", "list", "graph", "type-list"],
)
def test_job_posting_is_found(page: str) -> None:
    postings, broken = find_job_postings(f"<html><head>{page}</head></html>")

    assert [posting["title"] for posting in postings] == ["Junior Python Developer"]
    assert broken == 0


def test_other_types_and_broken_blocks_are_not_postings() -> None:
    page = _script({"@type": "Organization"}) + '<script type="application/ld+json">{oops</script>'

    assert find_job_postings(page) == ([], 1)


def test_posting_becomes_a_vacancy() -> None:
    vacancy = _vacancy(_posting())

    assert vacancy is not None
    assert vacancy.key == "web:abc"
    assert vacancy.url == "https://jobs.example.com/1"
    assert vacancy.company == "Acme"
    assert vacancy.description == "Python і FastAPI."
    assert vacancy.published_at == datetime(2026, 12, 1, 10, tzinfo=UTC)


def test_date_without_offset_gets_the_default_timezone() -> None:
    vacancy = _vacancy(_posting(datePosted="2026-12-01"))

    assert vacancy is not None
    assert vacancy.published_at == datetime(2026, 12, 1, tzinfo=KYIV)


@pytest.mark.parametrize(
    "posting",
    [
        _posting(hiringOrganization=None),
        _posting(hiringOrganization="Acme"),
        _posting(datePosted=None),
        _posting(datePosted="вчора"),
        _posting(title=""),
    ],
    ids=["no-company", "company-as-text", "no-date", "bad-date", "no-title"],
)
def test_incomplete_posting_gives_none(posting: dict[str, Any]) -> None:
    assert _vacancy(posting) is None


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"jobLocationType": "TELECOMMUTE"}, "Remote"),
        (
            {"jobLocation": [{"address": {"addressLocality": "Київ"}}, {"address": {}}]},
            "Київ",
        ),
        (
            {
                "jobLocationType": "TELECOMMUTE",
                "jobLocation": {"address": {"addressLocality": "Anywhere"}},
                "applicantLocationRequirements": [
                    {"@type": "Country", "name": "Ukraine"},
                    {"address": {"addressCountry": "PL"}},
                ],
            },
            "Remote, Ukraine, PL",
        ),
        ({}, None),
    ],
    ids=["remote", "city", "remote-regions", "nothing"],
)
def test_location(fields: dict[str, Any], expected: str | None) -> None:
    vacancy = _vacancy(_posting(**fields))

    assert vacancy is not None
    assert vacancy.location == expected


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        (
            {"currency": "USD", "value": {"minValue": 1000, "maxValue": 2000, "unitText": "MONTH"}},
            "1000-2000 USD/month",
        ),
        (
            {"currency": "UAH", "value": {"value": 5, "minValue": 300, "unitText": "HOUR"}},
            "300 UAH/hour",
        ),
        ({"currency": "EUR", "value": {"maxValue": 60000.0, "unitText": "year"}}, "60000 EUR/year"),
        ({"currency": "USD", "value": {"minValue": 1500, "unitText": "SPRINT"}}, "1500 USD"),
        ({"currency": "USD", "value": {}}, None),
        (None, None),
    ],
    ids=["range-month", "low-hour", "high-year", "unknown-period", "no-amount", "no-salary"],
)
def test_salary(salary: object, expected: str | None) -> None:
    vacancy = _vacancy(_posting(baseSalary=salary))

    assert vacancy is not None
    assert vacancy.salary_text == expected
