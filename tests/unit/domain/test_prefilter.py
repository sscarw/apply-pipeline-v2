from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from apply_pipeline.domain.criteria import Criterion, Priority
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.prefilter import QuickFilter, quick_filter
from apply_pipeline.domain.profile import CandidateProfile, Currency, Salary, WorkFormat
from apply_pipeline.domain.transitions import Source

CREATED_AT = datetime(2026, 12, 1, tzinfo=UTC)
REMOTE = frozenset({WorkFormat.REMOTE})
REMOTE_OR_LVIV = frozenset({WorkFormat.REMOTE, WorkFormat.OFFICE})


def _vacancy(**fields: Any) -> Vacancy:
    values: dict[str, Any] = {
        "source": Source.DOU,
        "external_id": "1",
        "url": "https://jobs.dou.ua/companies/acme/vacancies/1/",
        "title": "Junior Python Developer",
        "company": "Acme",
        "description": "Python",
        "published_at": CREATED_AT,
        **fields,
    }
    return Vacancy(**values)


def _profile(
    *,
    work_formats: frozenset[WorkFormat] = REMOTE_OR_LVIV,
    city: str | None = "Львів",
    min_salary: Salary | None = None,
    experience_years: int = 0,
) -> CandidateProfile:
    return CandidateProfile(
        user_id=UUID("00000000-0000-0000-0000-000000000001"),
        version=1,
        created_at=CREATED_AT,
        desired_roles=("Junior Python Developer",),
        experience_years=experience_years,
        skills=("Python",),
        work_formats=work_formats,
        criteria=(Criterion("python", "Python", Priority.MUST),),
        city=city,
        min_salary=min_salary,
    )


@pytest.mark.parametrize(
    "location",
    [
        "Remote, US Only",
        "Remote, UK Only",
        "Remote, Canada Only",
        "Remote, Latin America",
        "Remote, North America",
        "Remote, Asia",
        "Remote, Oceania",
        "Remote, Toronto",
    ],
)
def test_remote_only_for_a_region_without_ukraine_is_dropped(location: str) -> None:
    assert quick_filter(_vacancy(location=location), _profile()) == (QuickFilter.REGION,)


@pytest.mark.parametrize(
    "location",
    [
        "Remote",
        "Remote, Europe",
        "Remote, EMEA",
        "Remote, Worldwide",
        "Remote, UA",
        "Remote, POL",
        "Remote, US Only, Europe",
        "UKR",
        "UA",
        "віддалено",
        "за кордоном, віддалено",
        "Львів, віддалено",
        "Київ, віддалено",
        "Львів",
        "Львів, Рівне",
        "Lviv",
        "Hybrid, Київ, Львів",
        "",
        None,
    ],
)
def test_location_the_user_can_take_passes(location: str | None) -> None:
    assert quick_filter(_vacancy(location=location), _profile()) == ()


@pytest.mark.parametrize(
    "location",
    ["Київ", "Київ, Харків", "Суми, Сумська область", "Hybrid, Kyiv", "Warsaw"],
)
def test_office_in_another_city_is_dropped(location: str) -> None:
    failed = quick_filter(_vacancy(location=location), _profile())

    assert QuickFilter.OFFICE in failed


def test_office_is_dropped_for_someone_who_wants_remote_only() -> None:
    profile = _profile(work_formats=REMOTE, city=None)

    assert quick_filter(_vacancy(location="Львів"), profile) == (QuickFilter.OFFICE,)


def test_city_is_matched_in_any_spelling() -> None:
    profile = _profile(work_formats=frozenset({WorkFormat.HYBRID}), city="Kyiv")

    assert quick_filter(_vacancy(location="Hybrid, Київ"), profile) == ()
    assert quick_filter(_vacancy(location="Київ"), profile) == ()


USD_500 = Salary(500, Currency.USD)


@pytest.mark.parametrize(
    ("salary", "dropped"),
    [
        ("$300–450", True),
        ("до $400", True),
        ("$400", True),
        ("4000 USD/year", True),
        ("2 USD/hour", True),
        ("$560–2800", False),
        ("$500", False),
        ("від $300", False),
        ("від $300 до $1000", False),
        ("40000 USD/year", False),
        ("5 USD/hour", False),
        ("10000 UAH/month", False),
        ("€400", False),
        ("за домовленістю", False),
        (None, False),
    ],
)
def test_salary_below_the_minimum_in_the_same_currency_is_dropped(
    salary: str | None, dropped: bool
) -> None:
    failed = quick_filter(_vacancy(salary_text=salary), _profile(min_salary=USD_500))

    assert (QuickFilter.SALARY in failed) is dropped


def test_salary_is_not_checked_without_a_minimum() -> None:
    assert quick_filter(_vacancy(salary_text="$100"), _profile()) == ()


@pytest.mark.parametrize(
    "title",
    [
        "Senior Python Developer",
        "Sr. Python Engineer",
        "Python Team Lead",
        "TeamLead Python",
        "Tech Lead (Python)",
        "Lead Python Developer",
        "Lead Engineer",
        "Principal Engineer",
        "Solutions Architect",
        "Head of Engineering",
        "Старший інженер-програміст",
    ],
)
def test_senior_title_is_dropped_for_a_junior(title: str) -> None:
    assert quick_filter(_vacancy(title=title), _profile()) == (QuickFilter.LEVEL,)


@pytest.mark.parametrize(
    "title",
    [
        "Junior Python Developer",
        "Middle Python Developer",
        "Trainee Software Engineer",
        "Lead Generation Manager",
        "Python Developer (leading fintech)",
        "Інженер-програміст",
    ],
)
def test_other_titles_pass_for_a_junior(title: str) -> None:
    assert quick_filter(_vacancy(title=title), _profile()) == ()


def test_senior_title_passes_with_enough_experience() -> None:
    profile = _profile(experience_years=3)

    assert quick_filter(_vacancy(title="Senior Python Developer"), profile) == ()


def test_every_failed_filter_is_reported() -> None:
    vacancy = _vacancy(title="Senior Python Developer", location="Київ", salary_text="$300")

    failed = quick_filter(vacancy, _profile(min_salary=USD_500))

    assert failed == (QuickFilter.OFFICE, QuickFilter.SALARY, QuickFilter.LEVEL)
