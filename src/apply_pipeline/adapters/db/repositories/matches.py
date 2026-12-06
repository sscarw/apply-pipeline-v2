from datetime import datetime
from uuid import UUID

from sqlalchemy import case, exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from apply_pipeline.adapters.db.mappers import (
    apply_match_to_row,
    row_to_match,
)
from apply_pipeline.adapters.db.repositories.decisions import paid_attempt
from apply_pipeline.adapters.db.tables import JudgeDecisionRow, MatchRow, VacancyRow
from apply_pipeline.domain.errors import InvalidMatchError, NotFoundError
from apply_pipeline.domain.match import REJUDGE_STATUSES, Match
from apply_pipeline.domain.models import split_vacancy_key
from apply_pipeline.domain.transitions import MatchStatus


class SqlAlchemyMatchRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _vacancy_id(self, key: str) -> int | None:
        source, external_id = split_vacancy_key(key)

        statement = select(VacancyRow.id).where(
            VacancyRow.source == source.value,
            VacancyRow.external_id == external_id,
        )

        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def _load(
        self,
        user_id: UUID,
        vacancy_id: int,
    ) -> MatchRow | None:
        statement = (
            select(MatchRow)
            .where(
                MatchRow.user_id == user_id,
                MatchRow.vacancy_id == vacancy_id,
            )
            .options(
                joinedload(MatchRow.vacancy),
                selectinload(MatchRow.history),
            )
        )

        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def add_if_absent(self, match: Match) -> bool:
        if (
            match.status != MatchStatus.NEW
            or match.history
            or match.score
            or match.profile_version is not None
            or match.vacancy_changed_at is not None
            or match.score_stale
        ):
            raise InvalidMatchError("Only a new match without history or score can be added.")

        vacancy_id = await self._vacancy_id(match.vacancy_key)

        if vacancy_id is None:
            raise NotFoundError(
                "vacancy",
                match.vacancy_key,
            )

        statement = (
            insert(MatchRow)
            .values(
                user_id=match.user_id,
                vacancy_id=vacancy_id,
                status=match.status.value,
                created_at=match.created_at,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    MatchRow.user_id,
                    MatchRow.vacancy_id,
                ]
            )
            .returning(MatchRow.id)
        )

        inserted_id = await self._session.scalar(statement)

        return inserted_id is not None

    async def get(
        self,
        user_id: UUID,
        vacancy_key: str,
    ) -> Match | None:
        vacancy_id = await self._vacancy_id(vacancy_key)

        if vacancy_id is None:
            return None

        row = await self._load(
            user_id,
            vacancy_id,
        )

        if row is None:
            return None

        return row_to_match(row)

    async def save(self, match: Match) -> None:
        match_key = f"{match.user_id} / {match.vacancy_key}"

        vacancy_id = await self._vacancy_id(match.vacancy_key)

        if vacancy_id is None:
            raise NotFoundError(
                "match",
                match_key,
            )

        row = await self._load(
            match.user_id,
            vacancy_id,
        )

        if row is None:
            raise NotFoundError(
                "match",
                match_key,
            )

        apply_match_to_row(
            match,
            row,
        )

    async def list_for_user(
        self,
        user_id: UUID,
        *,
        status: MatchStatus,
        limit: int,
        include_archived: bool = True,
    ) -> list[Match]:
        statement = (
            select(MatchRow)
            .where(
                MatchRow.user_id == user_id,
                MatchRow.status == status.value,
            )
            .order_by(
                MatchRow.score_value.desc().nulls_last(),
                MatchRow.created_at.desc(),
            )
            .limit(limit)
            .options(
                joinedload(MatchRow.vacancy),
                selectinload(MatchRow.history),
            )
        )

        if not include_archived:
            statement = statement.join(MatchRow.vacancy).where(VacancyRow.archived_at.is_(None))

        result = await self._session.execute(statement)
        rows = result.unique().scalars().all()

        return [row_to_match(row) for row in rows]

    async def list_due(
        self,
        user_id: UUID,
        *,
        profile_version: int,
        prompt_version: str,
        limit: int,
    ) -> list[Match]:
        # Paid for under exactly this key: the decision log would refuse to pay again.
        attempted = exists().where(
            JudgeDecisionRow.match_id == MatchRow.id,
            JudgeDecisionRow.profile_version == profile_version,
            JudgeDecisionRow.prompt_version == prompt_version,
            JudgeDecisionRow.vacancy_hash == VacancyRow.content_hash,
            paid_attempt(),
        )

        statement = (
            select(MatchRow)
            .join(MatchRow.vacancy)
            .where(
                MatchRow.user_id == user_id,
                or_(MatchRow.status == MatchStatus.NEW.value, MatchRow.score_stale.is_(True)),
                VacancyRow.archived_at.is_(None),
                ~attempted,
            )
            .order_by(
                MatchRow.score_stale,
                # New matches: newest first. Stale ones: the oldest change first.
                case((MatchRow.score_stale.is_(False), MatchRow.created_at)).desc().nulls_last(),
                MatchRow.vacancy_changed_at,
                MatchRow.id,
            )
            .limit(limit)
            .options(
                joinedload(MatchRow.vacancy),
                selectinload(MatchRow.history),
            )
        )

        result = await self._session.execute(statement)

        return [row_to_match(row) for row in result.unique().scalars().all()]

    async def mark_vacancy_changed(self, vacancy_key: str, *, changed_at: datetime) -> int:
        vacancy_id = await self._vacancy_id(vacancy_key)

        if vacancy_id is None:
            return 0

        statement = (
            update(MatchRow)
            .where(
                MatchRow.vacancy_id == vacancy_id,
                MatchRow.status != MatchStatus.NEW.value,
            )
            .values(vacancy_changed_at=changed_at)
            # Rows already loaded in the session get the new value too.
            .execution_options(synchronize_session="fetch")
        )

        result = await self._session.execute(statement)
        marked = int(getattr(result, "rowcount", 0) or 0)

        # Only a score that is worth paying for again becomes stale.
        await self._session.execute(
            update(MatchRow)
            .where(
                MatchRow.vacancy_id == vacancy_id,
                MatchRow.status.in_([status.value for status in REJUDGE_STATUSES]),
                MatchRow.score_value.is_not(None),
            )
            .values(score_stale=True)
            .execution_options(synchronize_session="fetch")
        )

        return marked
