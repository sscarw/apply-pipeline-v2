"""Put a background task on the queue by hand; a running worker picks it up.

    uv run python scripts/enqueue.py ingest dou remote_ok
    uv run python scripts/enqueue.py judge-due
    uv run python scripts/enqueue.py judge --email me@example.com
    uv run python scripts/enqueue.py backfill --email me@example.com

Needs Redis (and the database for --email) from docker-compose.
"""

import argparse
import asyncio
import sys
from uuid import UUID

from apply_pipeline.config import get_settings
from apply_pipeline.domain.transitions import Source
from apply_pipeline.entrypoints.bootstrap import build_container
from apply_pipeline.entrypoints.celery_app import create_app
from apply_pipeline.entrypoints.jobs import (
    BACKFILL_USER,
    INGEST_SOURCE,
    JUDGE_DUE_USERS,
    JUDGE_USER,
)


async def user_id_by_email(email: str) -> UUID | None:
    container = build_container(get_settings())
    try:
        async with container.uow_factory() as uow:
            user = await uow.users.get_by_email(email)
    finally:
        await container.aclose()
    return None if user is None else user.id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="collect sources")
    ingest.add_argument("sources", nargs="+", choices=[source.value for source in Source])
    commands.add_parser("judge-due", help="judge every user with something due")
    for name, help_text in (("judge", "judge one user"), ("backfill", "backfill one user")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--email", required=True)
    args = parser.parse_args()

    app = create_app(get_settings())
    sent: list[tuple[str, tuple[str, ...]]] = []

    if args.command == "ingest":
        sent = [(INGEST_SOURCE, (source,)) for source in args.sources]
    elif args.command == "judge-due":
        sent = [(JUDGE_DUE_USERS, ())]
    else:
        user_id = asyncio.run(user_id_by_email(args.email), loop_factory=asyncio.SelectorEventLoop)
        if user_id is None:
            print(f"no user with email {args.email}")
            return 1
        task = JUDGE_USER if args.command == "judge" else BACKFILL_USER
        sent = [(task, (str(user_id),))]

    for name, task_args in sent:
        result = app.send_task(name, args=list(task_args))
        print(f"enqueued {name}{task_args} as {result.id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
