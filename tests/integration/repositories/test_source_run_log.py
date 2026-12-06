from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from apply_pipeline.adapters.db.repositories.source_runs import SqlAlchemySourceRunLog
from apply_pipeline.domain.sources import SourceRun
from apply_pipeline.domain.transitions import Source

from .factories import reload

STARTED = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def _run(source: Source, hours: int, **fields: object) -> SourceRun:
    started = STARTED + timedelta(hours=hours)
    return SourceRun(source, started, started + timedelta(minutes=3), **fields)  # type: ignore[arg-type]


async def test_run_round_trips(session: AsyncSession) -> None:
    log = SqlAlchemySourceRunLog(session)
    run = _run(
        Source.HAPPY_MONDAY,
        0,
        inserted=1,
        updated=2,
        unchanged=3,
        seen_without_details=4,
        archived=5,
        skipped=6,
        matches_created=7,
        matches_marked_changed=8,
        errors=("https://happymonday.ua/jobs/9: blocked (HTTP 429)",),
        blocked=True,
        run_id="5d0c6b1e-6a34-4f4a-8f43-2b8b5e0f9c11",
    )

    await log.record(run)
    await reload(session)

    assert await log.recent(Source.HAPPY_MONDAY, limit=5) == [run]


async def test_recent_runs_are_newest_first_and_per_source(session: AsyncSession) -> None:
    log = SqlAlchemySourceRunLog(session)
    first, second, third = (_run(Source.DJINNI, hours, inserted=1) for hours in (0, 1, 2))
    for run in (second, first, _run(Source.DOU, 3, inserted=1), third):
        await log.record(run)
    await reload(session)

    assert await log.recent(Source.DJINNI, limit=2) == [third, second]
    assert await log.recent(Source.DCZ, limit=2) == []
