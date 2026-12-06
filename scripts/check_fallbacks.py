"""Send one tiny request to every model of the judge's fallback chain and report.

    uv run python scripts/check_fallbacks.py

Costs money (about $0.001 for the chain), so it is run by hand after models or keys
change, never in CI. Exits with 1 when a model that has a key does not work; a model
without a key is reported and does not fail the check.
"""

import asyncio
import os
import sys

from apply_pipeline.adapters.llm.health import check_chain
from apply_pipeline.adapters.llm.models import judge_chain
from apply_pipeline.config import get_settings


async def main() -> int:
    settings = get_settings()
    checks = await check_chain(
        judge_chain(settings), timeout_seconds=settings.judge_call_timeout_seconds
    )

    for number, check in enumerate(checks, start=1):
        cost = "-" if check.cost_usd is None else f"${check.cost_usd:.6f}"
        print(
            f"{number}. {check.name:<24} {check.status.value:<12} "
            f"{check.seconds:5.1f}s  {cost:>10}  {check.detail}"
        )

    failed = [check for check in checks if check.failed]
    print("\nchain OK" if not failed else f"\n{len(failed)} model(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    # The library's console banner would mix into the report.
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    sys.exit(asyncio.run(main()))
