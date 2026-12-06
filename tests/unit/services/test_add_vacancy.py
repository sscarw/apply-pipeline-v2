from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from apply_pipeline.domain.errors import InvalidVacancyError, NotFoundError
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import LinkProblem, UpsertOutcome
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import User
from apply_pipeline.services.add_vacancy import MAX_PASTED_CHARS, AddResult, AddVacancyService

from .fakes import FakeLinkReader, FakeUnitOfWork, Store

USER_ID = UUID("00000000-0000-0000-0000-000000000001")
OTHER_ID = UUID("00000000-0000-0000-0000-000000000002")
CREATED_AT = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
LINK = "https://djinni.co/jobs/777-junior-python/"
OTHER_SITE = "https://careers.example.com/jobs/42"


def _vacancy(title: str = "Junior Python Developer") -> Vacancy:
    return Vacancy(
        source=Source.DJINNI,
        external_id="777",
        url=LINK,
        title=title,
        company="Acme",
        description="Python і FastAPI.",
        published_at=CREATED_AT,
    )


def _world(
    answers: dict[str, Vacancy | LinkProblem] | None = None,
) -> tuple[Store, FakeLinkReader, AddVacancyService]:
    store = Store()
    for user_id in (USER_ID, OTHER_ID):
        store.users[user_id] = User(
            id=user_id, email=f"{user_id}@example.com", created_at=CREATED_AT
        )
    reader = FakeLinkReader(store, answers or {})
    service = AddVacancyService(lambda: FakeUnitOfWork(store), reader, clock=lambda: NOW)
    return store, reader, service


async def _paste(
    service: AddVacancyService, url: str = OTHER_SITE, text: str = "Python."
) -> AddResult:
    return await service.add_by_text(
        USER_ID, url=url, title=" Junior Python ", company=" Acme ", text=f"  {text}  "
    )


async def test_link_is_read_with_no_transaction_and_becomes_a_new_match() -> None:
    store, reader, service = _world({LINK: _vacancy()})

    result = await service.add_by_link(USER_ID, LINK)

    assert result == AddResult(
        vacancy_key="djinni:777", match_created=True, outcome=UpsertOutcome.INSERTED
    )
    assert reader.open_during_reads == [0]
    assert store.match(USER_ID, "djinni:777").status is MatchStatus.NEW
    assert store.last_seen["djinni:777"] == NOW
    assert store.commits == 1


async def test_link_to_a_vacancy_the_user_already_has_creates_no_second_match() -> None:
    store, _reader, service = _world({LINK: _vacancy()})
    store.vacancies["djinni:777"] = _vacancy()
    store.add_match(Match(USER_ID, "djinni:777", CREATED_AT, status=MatchStatus.SHORTLISTED))

    result = await service.add_by_link(USER_ID, LINK)

    assert result.outcome is UpsertOutcome.UNCHANGED
    assert not result.match_created
    assert store.match(USER_ID, "djinni:777").status is MatchStatus.SHORTLISTED


async def test_link_with_newer_text_marks_other_users_matches_changed() -> None:
    store, _reader, service = _world({LINK: _vacancy()})
    store.vacancies["djinni:777"] = _vacancy(title="Old title")
    store.add_match(Match(OTHER_ID, "djinni:777", CREATED_AT, status=MatchStatus.JUDGED))

    result = await service.add_by_link(USER_ID, LINK)

    assert result.outcome is UpsertOutcome.UPDATED
    assert store.match(OTHER_ID, "djinni:777").vacancy_changed_at == NOW


async def test_unreadable_link_says_why_and_stores_nothing() -> None:
    store, _reader, service = _world({LINK: LinkProblem.BLOCKED})

    result = await service.add_by_link(USER_ID, LINK)

    assert result.problem is LinkProblem.BLOCKED
    assert result.vacancy_key is None
    assert LINK in result.detail
    assert store.vacancies == {}
    assert store.matches == {}


async def test_link_for_an_unknown_user_raises() -> None:
    _store, _reader, service = _world({LINK: _vacancy()})

    with pytest.raises(NotFoundError):
        await service.add_by_link(UUID(int=99), LINK)


async def test_pasted_text_becomes_a_vacancy_keyed_by_its_link() -> None:
    store, _reader, service = _world()

    result = await _paste(service)

    assert result == AddResult(
        vacancy_key="web:42", match_created=True, outcome=UpsertOutcome.INSERTED
    )
    vacancy = store.vacancies["web:42"]
    assert (vacancy.title, vacancy.company, vacancy.description) == (
        "Junior Python",
        "Acme",
        "Python.",
    )
    assert vacancy.published_at == NOW
    assert vacancy.location is None
    assert store.match(USER_ID, "web:42").status is MatchStatus.NEW


async def test_pasted_text_never_overwrites_a_stored_vacancy() -> None:
    store, _reader, service = _world()
    stored = replace(_vacancy(), source=Source.WEB, external_id="42", url=OTHER_SITE)
    store.vacancies["web:42"] = stored

    result = await _paste(service, text="Інший текст.")

    assert result.outcome is UpsertOutcome.UNCHANGED
    assert result.match_created
    assert store.vacancies["web:42"] == stored


async def test_pasted_text_needs_a_web_link() -> None:
    store, _reader, service = _world()

    result = await _paste(service, url="mailto:hr@example.com")

    assert result.problem is LinkProblem.UNSUPPORTED_LINK
    assert store.vacancies == {}


@pytest.mark.parametrize("text", ["   ", "x" * (MAX_PASTED_CHARS + 1)], ids=["empty", "too-long"])
async def test_bad_pasted_text_is_rejected(text: str) -> None:
    store, _reader, service = _world()

    with pytest.raises(InvalidVacancyError):
        await _paste(service, text=text)

    assert store.vacancies == {}


def test_result_has_exactly_one_of_key_and_problem() -> None:
    with pytest.raises(ValueError):
        AddResult()
    with pytest.raises(ValueError):
        AddResult(vacancy_key="djinni:1", problem=LinkProblem.FAILED)
