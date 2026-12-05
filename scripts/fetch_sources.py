"""Collect vacancies from every configured source and print what came back.

Nothing is stored yet (that is the ingest step, Day 8.2). Takes about a minute:
the sources are read politely, one request per host every few seconds.

    uv run python scripts/fetch_sources.py
"""

import asyncio

from apply_pipeline.config import get_settings
from apply_pipeline.entrypoints.bootstrap import build_container

SAMPLE = 5


async def main() -> None:
    container = build_container(get_settings())
    try:
        for source in container.sources:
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
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
