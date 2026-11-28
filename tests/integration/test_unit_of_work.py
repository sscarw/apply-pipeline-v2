"""The unit of work against a real PostgreSQL.

Unlike the repository tests, these commit for real, so every test removes what it
created afterwards.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from apply_pipeline.adapters.db.engine import create_session_factory
from apply_pipeline.adapters.db.tables import JudgeDecisionRow, MatchRow, UserRow, VacancyRow
from apply_pipeline.adapters.db.unit_of_work import SqlAlchemyUnitOfWork
from apply_pipeline.domain.criteria import CriterionResult, CriterionStatus
from apply_pipeline.domain.judge import JudgeUsage, JudgeVerdict
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.ports import UnitOfWork
from apply_pipeline.domain.profile import CandidateProfile
from apply_pipeline.domain.transitions import MatchStatus
from apply_pipeline.domain.user import Language
from apply_pipeline.services.judging import JudgingReport, JudgingService

from .repositories.factories import make_match, make_profile, make_user, make_vacancy

EXTERNAL_ID = "uow-1"
NOW = datetime(2026, 11, 15, 9, 0, tzinfo=UTC)


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(engine)


@pytest.fixture
async def cleanup(engine: AsyncEngine) -> AsyncIterator[list[UUID]]:
    """Collect user ids; afterwards delete them (matches and decisions cascade)."""
    user_ids: list[UUID] = []
    yield user_ids
    async with engine.begin() as connection:
        await connection.execute(delete(UserRow).where(UserRow.id.in_(user_ids)))
        await connection.execute(delete(VacancyRow).where(VacancyRow.external_id == EXTERNAL_ID))


def _checked_out(engine: AsyncEngine) -> int:
    return int(engine.sync_engine.pool.checkedout())  # type: ignore[attr-defined]


async def _user_exists(factory: async_sessionmaker[AsyncSession], user_id: UUID) -> bool:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        return await uow.users.get(user_id) is not None


async def test_satisfies_the_port(session_factory: async_sessionmaker[AsyncSession]) -> None:
    uow: UnitOfWork = SqlAlchemyUnitOfWork(session_factory)

    assert isinstance(uow, SqlAlchemyUnitOfWork)


async def test_commit_saves(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    user = make_user("uow-commit@example.com")
    cleanup.append(user.id)

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.add(user)
        await uow.commit()

    assert await _user_exists(session_factory, user.id)


async def test_without_commit_nothing_is_saved(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    user = make_user("uow-nocommit@example.com")
    cleanup.append(user.id)

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.add(user)

    assert not await _user_exists(session_factory, user.id)


async def test_error_rolls_back_and_propagates(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    user = make_user("uow-error@example.com")
    cleanup.append(user.id)

    with pytest.raises(RuntimeError, match="boom"):
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await uow.users.add(user)
            raise RuntimeError("boom")

    assert not await _user_exists(session_factory, user.id)


async def test_only_what_was_committed_survives(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    first = make_user("uow-first@example.com")
    second = make_user("uow-second@example.com")
    cleanup.extend([first.id, second.id])

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.add(first)
        await uow.commit()
        await uow.users.add(second)

    assert await _user_exists(session_factory, first.id)
    assert not await _user_exists(session_factory, second.id)


async def test_repositories_share_one_transaction(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    # The profile's foreign key needs the user, which exists only in this transaction.
    user = make_user("uow-shared@example.com")
    cleanup.append(user.id)

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.add(user)
        await uow.profiles.add(make_profile(user.id))
        await uow.commit()

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.profiles.get_latest(user.id) is not None


async def test_connection_goes_back_to_the_pool(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.get(UUID(int=0))
        assert _checked_out(engine) == 1

    assert _checked_out(engine) == 0


async def test_one_instance_can_be_entered_again(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    user = make_user("uow-reuse@example.com")
    cleanup.append(user.id)
    uow = SqlAlchemyUnitOfWork(session_factory)

    async with uow:
        await uow.users.add(user)
        await uow.commit()
    async with uow:
        assert await uow.users.get(user.id) == user


class _AlwaysPasses:
    prompt_version = "judge_v2"

    def __init__(self) -> None:
        self.calls = 0

    async def judge(
        self,
        vacancy: Vacancy,
        profile: CandidateProfile,
        *,
        language: Language,
    ) -> JudgeVerdict:
        self.calls += 1
        results = (CriterionResult("python", CriterionStatus.MET, "Build LLM agents in Python."),)
        usage = JudgeUsage("gpt-6-luna", 2300, 400, 1500, Decimal("0.0004"))
        return JudgeVerdict(results, "Python.", "judge_v2", usage, None, 0)


async def test_service_end_to_end_with_real_database(
    session_factory: async_sessionmaker[AsyncSession],
    cleanup: list[UUID],
) -> None:
    user = make_user("uow-e2e@example.com")
    cleanup.append(user.id)
    vacancy = make_vacancy(EXTERNAL_ID)
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.add(user)
        await uow.profiles.add(make_profile(user.id))
        await uow.vacancies.add_if_absent(vacancy)
        await uow.matches.add_if_absent(make_match(user.id, vacancy.key))
        await uow.commit()

    judge = _AlwaysPasses()
    service = JudgingService(
        lambda: SqlAlchemyUnitOfWork(session_factory), judge, clock=lambda: NOW
    )

    first = await service.judge_new_matches(user.id, limit=10)
    second = await service.judge_new_matches(user.id, limit=10)

    assert first == JudgingReport(judged=1)
    assert second == JudgingReport()
    assert judge.calls == 1
    async with session_factory() as session:
        status = await session.scalar(select(MatchRow.status).where(MatchRow.user_id == user.id))
        decisions = (await session.scalars(select(JudgeDecisionRow.vacancy_hash))).all()
    assert status == MatchStatus.JUDGED.value
    assert decisions == [vacancy.content_hash]
