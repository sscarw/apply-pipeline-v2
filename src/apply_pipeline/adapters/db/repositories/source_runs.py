from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apply_pipeline.adapters.db.mappers import row_to_source_run, source_run_to_row
from apply_pipeline.adapters.db.tables import SourceRunRow
from apply_pipeline.domain.sources import SourceRun
from apply_pipeline.domain.transitions import Source


class SqlAlchemySourceRunLog:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, run: SourceRun) -> None:
        self._session.add(source_run_to_row(run))
        await self._session.flush()

    async def recent(self, source: Source, *, limit: int) -> list[SourceRun]:
        statement = (
            select(SourceRunRow)
            .where(SourceRunRow.source == source.value)
            .order_by(SourceRunRow.started_at.desc(), SourceRunRow.id.desc())
            .limit(limit)
        )

        result = await self._session.scalars(statement)

        return [row_to_source_run(row) for row in result]
