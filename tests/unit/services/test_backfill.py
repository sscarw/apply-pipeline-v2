from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from apply_pipeline.domain.criteria import Criterion, Priority
from apply_pipeline.domain.errors import NotFoundError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile, WorkFormat
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import User
from apply_pipeline.services.backfill import BackfillService

from .fakes import FakeUnitOfWork, Store

USER_ID = UUID("00000000-0000-0000-0000-000000000001")
CREATED_AT = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


def _store(*, profile: bool = True, active: bool = True) -> Store:
    store = Store()
    store.users[USER_ID] = User(
        id=USER_ID, email="new@example.com", created_at=NOW, is_active=active
    )
    if profile:
        store.profiles[USER_ID] = CandidateProfile(
            user_id=USER_ID,
            version=1,
            created_at=NOW,
            desired_roles=("Junior Python Developer",),
            experience_years=0,
            skills=("Python",),
            work_formats=frozenset({WorkFormat.REMOTE}),
            criteria=(Criterion("python", "Python", Priority.MUST),),
        )
    for external_id, days_ago in (("fresh", 1), ("week", 7), ("old", 8), ("gone", 2)):
        vacancy = Vacancy(
            source=Source.DOU,
            external_id=external_id,
            url=f"https://jobs.dou.ua/{external_id}/",
            title="Python",
            company="Acme",
            description="Python.",
            published_at=CREATED_AT,
        )
        store.vacancies[vacancy.key] = vacancy
        store.last_seen[vacancy.key] = NOW - timedelta(days=days_ago)
    store.archived["dou:gone"] = NOW
    return store


def _service(store: Store) -> BackfillService:
    return BackfillService(
        lambda: FakeUnitOfWork(store), clock=lambda: NOW, days=7, sources={Source.DOU}
    )


async def test_new_user_gets_matches_for_the_last_days() -> None:
    store = _store()

    created = await _service(store).backfill(USER_ID)

    assert created == 2
    assert {key for _, key in store.matches} == {"dou:fresh", "dou:week"}
    assert all(match.status is MatchStatus.NEW for match in store.matches.values())


async def test_running_it_again_creates_nothing() -> None:
    store = _store()
    await _service(store).backfill(USER_ID)

    assert await _service(store).backfill(USER_ID) == 0
    assert len(store.matches) == 2


@pytest.mark.parametrize("kwargs", [{"profile": False}, {"active": False}])
async def test_no_matches_without_a_profile_or_for_an_inactive_user(
    kwargs: dict[str, bool],
) -> None:
    store = _store(**kwargs)

    assert await _service(store).backfill(USER_ID) == 0
    assert store.matches == {}


async def test_unknown_user_fails_loudly() -> None:
    with pytest.raises(NotFoundError):
        await _service(_store()).backfill(UUID(int=99))


def test_days_below_one_are_rejected() -> None:
    with pytest.raises(ValueError, match="days"):
        BackfillService(
            lambda: FakeUnitOfWork(Store()), clock=lambda: NOW, days=0, sources={Source.DOU}
        )


async def test_vacancies_added_by_hand_or_from_disabled_sources_are_not_given() -> None:
    store = _store()
    for source, external_id in ((Source.WEB, "pasted"), (Source.WORK_UA, "blocked")):
        vacancy = Vacancy(
            source=source,
            external_id=external_id,
            url=f"https://example.com/{external_id}",
            title="Python",
            company="Acme",
            description="Text another user pasted.",
            published_at=CREATED_AT,
        )
        store.vacancies[vacancy.key] = vacancy
        store.last_seen[vacancy.key] = NOW

    assert await _service(store).backfill(USER_ID) == 2
    assert {key for _, key in store.matches} == {"dou:fresh", "dou:week"}


def test_web_cannot_be_a_backfill_source() -> None:
    with pytest.raises(ValueError, match="web"):
        BackfillService(
            lambda: FakeUnitOfWork(Store()), clock=lambda: NOW, days=7, sources={Source.WEB}
        )
