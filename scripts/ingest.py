"""Collect vacancies from the enabled sources, store them and create matches.

Needs the database from docker-compose with migrations applied. Prints one line per
source; judging the new matches is a separate step (scripts/judge_matches.py). Name
sources to ingest only those:

    uv run python scripts/ingest.py
    uv run python scripts/ingest.py dou remote_ok
"""

import asyncio
import sys

from apply_pipeline.config import get_settings
from apply_pipeline.domain.transitions import Source
from apply_pipeline.entrypoints.bootstrap import build_container


async def main(names: list[str]) -> None:
    only = frozenset(Source(name) for name in names)
    container = build_container(get_settings())
    try:
        reports = await container.ingest.run(only)
    finally:
        await container.aclose()

    for report in reports:
        state = "OK" if report.is_healthy else "NEEDS ATTENTION"
        print(
            f"== {report.source.value}: {report.inserted} new, {report.updated} changed, "
            f"{report.unchanged} unchanged, {report.skipped} skipped; "
            f"{report.matches_created} matches created, "
            f"{report.matches_marked_changed} marked changed [{state}]"
        )
        if report.blocked:
            print("   blocked: the site refused us, the run for it stopped")
        for error in report.errors:
            print(f"   error: {error}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]), loop_factory=asyncio.SelectorEventLoop)
