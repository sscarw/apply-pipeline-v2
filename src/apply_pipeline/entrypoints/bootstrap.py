"""Composition root: the only place where concrete adapters are wired together."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

from sqlalchemy.ext.asyncio import AsyncEngine

from apply_pipeline.adapters.db.engine import create_engine, create_session_factory
from apply_pipeline.adapters.db.unit_of_work import SqlAlchemyUnitOfWork
from apply_pipeline.adapters.llm.judge_agent import build_judge_agent
from apply_pipeline.adapters.llm.judge_graph import LangGraphVacancyJudge, build_judge_graph
from apply_pipeline.adapters.llm.models import build_judge_model
from apply_pipeline.config import Settings
from apply_pipeline.domain.ports import UnitOfWork
from apply_pipeline.services.judging import JudgingService


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Container:
    engine: AsyncEngine
    uow_factory: Callable[[], UnitOfWork]
    judging: JudgingService

    async def aclose(self) -> None:
        """Close every pooled connection; call it once when the process is done."""
        await self.engine.dispose()


def build_container(settings: Settings) -> Container:
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    # A factory, not an instance: every transaction gets its own unit of work.
    uow_factory: Callable[[], UnitOfWork] = partial(SqlAlchemyUnitOfWork, session_factory)

    judge = LangGraphVacancyJudge(build_judge_graph(build_judge_agent(build_judge_model(settings))))
    judging = JudgingService(uow_factory, judge, clock=utc_now)

    return Container(engine=engine, uow_factory=uow_factory, judging=judging)
