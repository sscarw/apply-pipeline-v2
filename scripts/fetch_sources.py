"""Collect vacancies from every configured source and print what came back.

Nothing is stored yet (that is the ingest step, Day 8.2). Takes several minutes:
the sources are read politely, one request per host every few seconds, and work.ua
and robota.ua need one request per vacancy. Only ENABLED_SOURCES are read; name some
of them to read only those:

    uv run python scripts/fetch_sources.py
    uv run python scripts/fetch_sources.py dou
"""

import asyncio
import sys

from apply_pipeline.config import get_settings
from apply_pipeline.entrypoints.bootstrap import build_container

SAMPLE = 5


async def main(only: set[str]) -> None:
    container = build_container(get_settings())
    try:
        for source in container.sources:
            if only and source.source.value not in only:
                continue
            batch = await source.fetch()
            state = "OK" if batch.is_healthy else "NEEDS ATTENTION"
            print(f"== {batch.source.value}: {len(batch.vacancies)} vacancies, ", end="")
            print(f"{batch.skipped} skipped, blocked={batch.blocked} [{state}]")
            for error in batch.errors:
                print(f"   error: {error}")
            for vacancy in batch.vacancies[:SAMPLE]:
                details = " | ".join(
                    part for part in (vacancy.location, vacancy.salary_text) if part
                )
                print(f"   {vacancy.key:16} {vacancy.title} | {vacancy.company} | {details}")
    finally:
        await container.aclose()


if __name__ == "__main__":
    asyncio.run(main(set(sys.argv[1:])), loop_factory=asyncio.SelectorEventLoop)
