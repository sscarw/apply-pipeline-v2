"""Fill the local database with one user, their profile, labelled vacancies and matches.

Safe to run again: existing rows are kept and only what is missing is added.

    uv run python scripts/seed_local.py
"""

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from judge_sample import load_labelled
from my_profile import build_my_profile

from apply_pipeline.adapters.db.engine import create_engine, create_session_factory
from apply_pipeline.adapters.db.unit_of_work import SqlAlchemyUnitOfWork
from apply_pipeline.config import get_settings
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.user import Language, User

# The labelled set lives in the old v1 project next to this repository.
DEFAULT_DATA = (
    Path(__file__).resolve().parents[3] / "apply-pipeline" / "data" / "labelled_full.json"
)
DEFAULT_EMAIL = "me@example.com"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", type=Path, nargs="?", default=DEFAULT_DATA)
    parser.add_argument("--email", default=DEFAULT_EMAIL)
    args = parser.parse_args()

    engine = create_engine(get_settings())
    try:
        uow = SqlAlchemyUnitOfWork(create_session_factory(engine))
        now = datetime.now(UTC)

        async with uow:
            user = await uow.users.get_by_email(args.email)
            if user is None:
                user = User(id=uuid4(), email=args.email, created_at=now, language=Language.UK)
                await uow.users.add(user)
                print(f"user created: {user.email}")
            else:
                print(f"user exists: {user.email}")

            if await uow.profiles.get_latest(user.id) is None:
                await uow.profiles.add(build_my_profile(user.id, now=now))
                print("profile v1 created")
            else:
                print("profile exists")

            new_vacancies = new_matches = 0
            labelled = load_labelled(args.path, limit=10_000)
            for vacancy, _label in labelled:
                new_vacancies += await uow.vacancies.add_if_absent(vacancy)
                match = Match(user_id=user.id, vacancy_key=vacancy.key, created_at=now)
                new_matches += await uow.matches.add_if_absent(match)

            await uow.commit()

        print(f"vacancies: {len(labelled)} in file, {new_vacancies} new")
        print(f"matches: {new_matches} new")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
