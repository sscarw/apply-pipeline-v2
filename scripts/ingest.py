"""Collect vacancies from the enabled sources, store them and create matches.

Needs the database from docker-compose with migrations applied. Prints one line per
source and exits with code 1 when a source needs attention, so a scheduler can alert.
Judging the new matches is a separate step (scripts/judge_matches.py). Name sources
to ingest only those:

    uv run python scripts/ingest.py
    uv run python scripts/ingest.py dou remote_ok
"""

import asyncio
import sys

from apply_pipeline.config import get_settings
from apply_pipeline.domain.sources import unhealthy_streak
from apply_pipeline.domain.transitions import Source
from apply_pipeline.entrypoints.bootstrap import build_container
from apply_pipeline.logs import configure_logging
from apply_pipeline.run_context import run_scope

HISTORY = 10


async def main(names: list[str]) -> int:
    only = frozenset(Source(name) for name in names)
    container = build_container(get_settings())
    try:
        runs = await container.ingest.run(only)
        async with container.uow_factory() as uow:
            streaks = {
                run.source: unhealthy_streak(
                    await uow.source_runs.recent(run.source, limit=HISTORY)
                )
                for run in runs
            }
    finally:
        await container.aclose()

    for run in runs:
        state = "OK" if run.is_healthy else f"NEEDS ATTENTION ({streaks[run.source]} runs in a row)"
        seconds = (run.finished_at - run.started_at).total_seconds()
        print(
            f"== {run.source.value}: {run.inserted} new, {run.updated} changed, "
            f"{run.unchanged} unchanged, {run.seen_without_details} seen without details, "
            f"{run.skipped} skipped, {run.archived} archived; "
            f"{run.matches_created} matches created, "
            f"{run.matches_marked_changed} marked changed; {seconds:.0f}s [{state}]"
        )
        if run.blocked:
            print("   blocked: the site refused us, the run for it stopped")
        for error in run.errors:
            print(f"   error: {error}")

    return 0 if all(run.is_healthy for run in runs) else 1


if __name__ == "__main__":
    # Log lines (JSON) go to stderr, the report below to stdout.
    configure_logging(get_settings().log_level, stream=sys.stderr)
    with run_scope("script.ingest"):
        sys.exit(asyncio.run(main(sys.argv[1:]), loop_factory=asyncio.SelectorEventLoop))
