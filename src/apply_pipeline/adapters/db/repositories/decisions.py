from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, Numeric, and_, case, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apply_pipeline.adapters.db.mappers import verdict_to_decision_row
from apply_pipeline.adapters.db.tables import (
    JudgeDecisionRow,
    MatchRow,
    VacancyRow,
)
from apply_pipeline.domain.budget import DEFAULT_CALL_COST
from apply_pipeline.domain.errors import NotFoundError
from apply_pipeline.domain.judge import JudgeFailure, JudgeVerdict
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import split_vacancy_key


def paid_attempt() -> ColumnElement[bool]:
    """A decision that cost money: a success or an answer that was never valid."""
    return or_(
        JudgeDecisionRow.failure.is_(None),
        JudgeDecisionRow.failure == JudgeFailure.INVALID_OUTPUT.value,
    )


def _spend() -> ColumnElement[Decimal]:
    """The money the decisions cost; a paid call whose price is unknown counts as
    DEFAULT_CALL_COST, so a model missing from the price list cannot bypass a budget."""
    unknown_price = and_(JudgeDecisionRow.cost_usd.is_(None), paid_attempt())
    charged = case(
        (unknown_price, literal(DEFAULT_CALL_COST, Numeric(12, 6))),
        else_=JudgeDecisionRow.cost_usd,
    )
    return func.coalesce(func.sum(charged), 0)


class SqlAlchemyJudgeDecisionLog:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _match_id(
        self,
        match: Match,
    ) -> int | None:
        source, external_id = split_vacancy_key(match.vacancy_key)

        statement = (
            select(MatchRow.id)
            .join(
                VacancyRow,
                MatchRow.vacancy_id == VacancyRow.id,
            )
            .where(
                MatchRow.user_id == match.user_id,
                VacancyRow.source == source.value,
                VacancyRow.external_id == external_id,
            )
        )

        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def record(
        self,
        match: Match,
        verdict: JudgeVerdict,
        *,
        profile_version: int,
        vacancy_hash: str,
        decided_at: datetime,
        run_id: str | None = None,
    ) -> None:
        match_id = await self._match_id(match)

        if match_id is None:
            raise NotFoundError(
                "match",
                f"{match.user_id} / {match.vacancy_key}",
            )

        row = verdict_to_decision_row(
            verdict,
            match_id=match_id,
            profile_version=profile_version,
            vacancy_hash=vacancy_hash,
            decided_at=decided_at,
            run_id=run_id,
        )

        self._session.add(row)

    async def was_attempted(
        self,
        match: Match,
        *,
        profile_version: int,
        prompt_version: str,
        vacancy_hash: str,
    ) -> bool:
        match_id = await self._match_id(match)

        if match_id is None:
            return False

        statement = select(
            exists().where(
                JudgeDecisionRow.match_id == match_id,
                JudgeDecisionRow.profile_version == profile_version,
                JudgeDecisionRow.prompt_version == prompt_version,
                JudgeDecisionRow.vacancy_hash == vacancy_hash,
                paid_attempt(),
            )
        )

        result = await self._session.execute(statement)

        return bool(result.scalar())

    async def spent_since(
        self,
        user_id: UUID,
        *,
        since: datetime,
    ) -> Decimal:
        statement = (
            select(_spend())
            .join(
                MatchRow,
                JudgeDecisionRow.match_id == MatchRow.id,
            )
            .where(
                MatchRow.user_id == user_id,
                JudgeDecisionRow.decided_at >= since,
            )
        )

        result = await self._session.execute(statement)

        spent = result.scalar()

        return Decimal("0") if spent is None else Decimal(spent)

    async def total_spent_since(self, since: datetime) -> Decimal:
        statement = select(_spend()).where(JudgeDecisionRow.decided_at >= since)

        spent = (await self._session.execute(statement)).scalar()

        return Decimal("0") if spent is None else Decimal(spent)

    async def recent_costs(self, *, limit: int) -> list[Decimal]:
        statement = (
            select(JudgeDecisionRow.cost_usd)
            .where(JudgeDecisionRow.cost_usd.is_not(None))
            .order_by(JudgeDecisionRow.decided_at.desc(), JudgeDecisionRow.id.desc())
            .limit(limit)
        )

        result = await self._session.scalars(statement)

        return [cost for cost in result if cost is not None]
