"""Add a vacancy to a user's list by its link, or by pasting its text from a file.

    uv run python scripts/add_vacancy.py --email me@example.com --url https://...
    uv run python scripts/add_vacancy.py --email me@example.com --url https://... \
        --title "Junior Python Developer" --company Acme --text-file vacancy.txt

With --text-file the page is not fetched: use it when a site refuses automated
requests. The new match is judged on the next scripts/judge_matches.py run.
"""

import argparse
import asyncio
from pathlib import Path

from apply_pipeline.config import get_settings
from apply_pipeline.entrypoints.bootstrap import build_container


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--title")
    parser.add_argument("--company")
    parser.add_argument("--text-file", type=Path)
    args = parser.parse_args()

    container = build_container(get_settings())
    try:
        async with container.uow_factory() as uow:
            user = await uow.users.get_by_email(args.email)
        if user is None:
            raise SystemExit(f"no user with email {args.email}; run scripts/seed_local.py first")

        if args.text_file is None:
            result = await container.add_vacancy.add_by_link(user.id, args.url)
        else:
            if not args.title or not args.company:
                raise SystemExit("--title and --company are required with --text-file")
            result = await container.add_vacancy.add_by_text(
                user.id,
                url=args.url,
                title=args.title,
                company=args.company,
                text=args.text_file.read_text(encoding="utf-8"),
            )
    finally:
        await container.aclose()

    if result.problem is not None:
        print(f"not added: {result.problem.value} ({result.detail})")
        if result.problem.value in ("blocked", "no_vacancy"):
            print("paste the vacancy text instead: --title, --company and --text-file")
        raise SystemExit(1)

    state = "added to your list" if result.match_created else "already in your list"
    print(f"{result.vacancy_key}: {state} (vacancy {result.outcome})")


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
