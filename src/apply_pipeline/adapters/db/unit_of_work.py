from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apply_pipeline.adapters.db.repositories.decisions import SqlAlchemyJudgeDecisionLog
from apply_pipeline.adapters.db.repositories.matches import SqlAlchemyMatchRepository
from apply_pipeline.adapters.db.repositories.profiles import SqlAlchemyProfileRepository
from apply_pipeline.adapters.db.repositories.source_runs import SqlAlchemySourceRunLog
from apply_pipeline.adapters.db.repositories.users import SqlAlchemyUserRepository
from apply_pipeline.adapters.db.repositories.vacancies import SqlAlchemyVacancyRepository
from apply_pipeline.domain.ports import (
    JudgeDecisionLog,
    MatchRepository,
    ProfileRepository,
    SourceRunLog,
    UserRepository,
    VacancyRepository,
)


class SqlAlchemyUnitOfWork:
    """UnitOfWork over one AsyncSession; every repository shares that session.

    A new session is opened on every `async with`, so one instance can be reused,
    but a factory that returns a fresh instance per transaction is clearer.
    """

    # Typed as ports, so mypy checks that every repository really fits its port.
    vacancies: VacancyRepository
    users: UserRepository
    profiles: ProfileRepository
    matches: MatchRepository
    decisions: JudgeDecisionLog
    source_runs: SourceRunLog
    _session: AsyncSession

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self.vacancies = SqlAlchemyVacancyRepository(self._session)
        self.users = SqlAlchemyUserRepository(self._session)
        self.profiles = SqlAlchemyProfileRepository(self._session)
        self.matches = SqlAlchemyMatchRepository(self._session)
        self.decisions = SqlAlchemyJudgeDecisionLog(self._session)
        self.source_runs = SqlAlchemySourceRunLog(self._session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            # After a successful commit there is nothing left, so this is a no-op.
            await self.rollback()
        finally:
            # Even if the rollback fails, the connection must go back to the pool.
            await self._session.close()

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()
