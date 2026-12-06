"""Judge a user's new matches with the real judge and print the best ones.

    uv run python scripts/judge_matches.py --email me@example.com --limit 5

Costs real money: about $0.0004 per vacancy with gpt-6-luna.
"""

import argparse
import asyncio
import sys

from apply_pipeline.config import get_settings
from apply_pipeline.domain.transitions import MatchStatus
from apply_pipeline.entrypoints.bootstrap import build_container
from apply_pipeline.logs import configure_logging
from apply_pipeline.run_context import run_scope

TOP = 10


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    container = build_container(get_settings())
    try:
        async with container.uow_factory() as uow:
            user = await uow.users.get_by_email(args.email)
        if user is None:
            print(f"no user with email {args.email}; run scripts/seed_local.py first")
            raise SystemExit(1)

        report = await container.judging.judge_new_matches(user.id, limit=args.limit)

        print(f"judged:         {report.judged}")
        print(f"filtered out:   {report.filtered_out}")
        print(f"unavailable:    {report.unavailable}")
        print(f"rejected:       {report.rejected}")
        print(f"invalid output: {report.invalid_output}")
        print(f"skipped:        {report.skipped}")
        print(f"prefiltered:    {report.prefiltered}")
        print(f"stopped early:  {report.stopped_early}")
        print(f"budget reached: {report.budget_exhausted}")
        if report.rejected > 0:
            print(
                "\nthe provider rejected our request: "
                "check the key, model name and request parameters"
            )

        async with container.uow_factory() as uow:
            best = await uow.matches.list_for_user(user.id, status=MatchStatus.JUDGED, limit=TOP)
            print(f"\ntop {TOP} judged ('?' = more than half of the criteria unknown):")
            for match in best:
                vacancy = await uow.vacancies.get(match.vacancy_key)
                if match.score is None or vacancy is None:
                    continue
                mark = "?" if match.score.is_low_confidence else " "
                print(f"{match.score.value:>4}{mark} {vacancy.title} | {vacancy.company}")
    finally:
        await container.aclose()


if __name__ == "__main__":
    # Log lines (JSON, one llm_usage per call) go to stderr, the report to stdout.
    configure_logging(get_settings().log_level, stream=sys.stderr)
    with run_scope("script.judge_matches"):
        asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
