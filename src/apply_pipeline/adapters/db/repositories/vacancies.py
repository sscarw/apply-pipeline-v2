from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from apply_pipeline.adapters.db.mappers import row_to_vacancy
from apply_pipeline.adapters.db.tables import VacancyRow
from apply_pipeline.domain.models import (
    Vacancy,
    make_vacancy_key,
    split_vacancy_key,
)
from apply_pipeline.domain.sources import UpsertOutcome
from apply_pipeline.domain.transitions import Source


def _content(vacancy: Vacancy) -> dict[str, Any]:
    """The columns that come from the vacancy itself; overwritten when its text changes."""
    return {
        "url": vacancy.url,
        "title": vacancy.title,
        "company": vacancy.company,
        "description": vacancy.description,
        "published_at": vacancy.published_at,
        "location": vacancy.location,
        "salary_text": vacancy.salary_text,
        "content_hash": vacancy.content_hash,
    }


class SqlAlchemyVacancyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_if_absent(self, vacancy: Vacancy) -> bool:
        statement = (
            insert(VacancyRow)
            .values(
                source=vacancy.source.value,
                external_id=vacancy.external_id,
                **_content(vacancy),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    VacancyRow.source,
                    VacancyRow.external_id,
                ]
            )
            .returning(VacancyRow.id)
        )

        inserted_id = await self._session.scalar(statement)

        return inserted_id is not None

    async def upsert(self, vacancy: Vacancy, *, seen_at: datetime) -> UpsertOutcome:
        inserted_id = await self._session.scalar(
            insert(VacancyRow)
            .values(
                source=vacancy.source.value,
                external_id=vacancy.external_id,
                last_seen_at=seen_at,
                content_checked_at=seen_at,
                **_content(vacancy),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    VacancyRow.source,
                    VacancyRow.external_id,
                ]
            )
            .returning(VacancyRow.id)
        )
        if inserted_id is not None:
            return UpsertOutcome.INSERTED

        # The row exists. Lock it, so two runs storing the same vacancy at once cannot
        # both decide it changed (block 9 adds a lock per run; this keeps the row consistent).
        row = await self._session.scalar(
            select(VacancyRow)
            .where(
                VacancyRow.source == vacancy.source.value,
                VacancyRow.external_id == vacancy.external_id,
            )
            .with_for_update()
            # A row already loaded in this session would otherwise keep its old values.
            .execution_options(populate_existing=True)
        )
        if row is None:  # deleted between the two statements
            raise RuntimeError(f"vacancy {vacancy.key} disappeared while being stored")

        row.last_seen_at = seen_at
        row.content_checked_at = seen_at
        row.archived_at = None

        if row.content_hash == vacancy.content_hash:
            return UpsertOutcome.UNCHANGED

        # A row from before ingest has no hash: fill it without calling it a change.
        outcome = UpsertOutcome.UNCHANGED if row.content_hash is None else UpsertOutcome.UPDATED
        for column, value in _content(vacancy).items():
            setattr(row, column, value)
        return outcome

    async def get(self, key: str) -> Vacancy | None:
        source, external_id = split_vacancy_key(key)

        statement = select(VacancyRow).where(
            VacancyRow.source == source.value,
            VacancyRow.external_id == external_id,
        )

        result = await self._session.execute(statement)
        row = result.scalar_one_or_none()

        if row is None:
            return None

        return row_to_vacancy(row)

    async def fresh_external_ids(
        self, source: Source, *, checked_since: datetime
    ) -> frozenset[str]:
        statement = select(VacancyRow.external_id).where(
            VacancyRow.source == source.value,
            VacancyRow.content_checked_at >= checked_since,
        )

        result = await self._session.scalars(statement)

        return frozenset(result)

    async def touch(self, source: Source, external_ids: Sequence[str], *, seen_at: datetime) -> int:
        if not external_ids:
            return 0

        statement = (
            update(VacancyRow)
            .where(
                VacancyRow.source == source.value,
                VacancyRow.external_id.in_(external_ids),
            )
            .values(last_seen_at=seen_at, archived_at=None)
            .execution_options(synchronize_session=False)
        )

        result = await self._session.execute(statement)

        return int(getattr(result, "rowcount", 0) or 0)

    async def archive_unseen(self, source: Source, *, seen_before: datetime, now: datetime) -> int:
        statement = (
            update(VacancyRow)
            .where(
                VacancyRow.source == source.value,
                VacancyRow.last_seen_at < seen_before,
                VacancyRow.archived_at.is_(None),
            )
            .values(archived_at=now)
            .execution_options(synchronize_session=False)
        )

        result = await self._session.execute(statement)

        return int(getattr(result, "rowcount", 0) or 0)

    async def keys_seen_since(self, since: datetime, *, sources: Collection[Source]) -> list[str]:
        if not sources:
            return []
        statement = (
            select(VacancyRow.source, VacancyRow.external_id)
            .where(
                VacancyRow.last_seen_at >= since,
                VacancyRow.archived_at.is_(None),
                VacancyRow.source.in_([source.value for source in sources]),
            )
            .order_by(VacancyRow.last_seen_at, VacancyRow.id)
        )

        result = await self._session.execute(statement)

        return [
            make_vacancy_key(Source(source), external_id) for source, external_id in result.all()
        ]
