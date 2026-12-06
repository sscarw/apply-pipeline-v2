"""Give a user matches for the vacancies collected before they joined.

Ingest creates matches only for vacancies it sees for the first time, so a new user
would otherwise wait for new vacancies to have a feed. Backfill gives them a `new`
match for every vacancy not archived and seen in the last `days`; judging them is a
separate step, like after ingest.

Only vacancies of the collected sources are given: a vacancy another user added by hand
(a `web` link, or text pasted for a blocked site) belongs to that user's feed, and its
pasted text must not reach anyone else.
"""

from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from uuid import UUID

from apply_pipeline.domain.errors import NotFoundError
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.ports import UnitOfWork
from apply_pipeline.domain.transitions import Source


class BackfillService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        *,
        clock: Callable[[], datetime],
        days: int,
        sources: Collection[Source],
    ) -> None:
        if days < 1:
            raise ValueError("days must be at least 1")
        if Source.WEB in sources:
            raise ValueError("web vacancies are added by hand and are never backfilled")
        self._uow_factory = uow_factory
        self._sources = frozenset(sources)
        self._clock = clock
        self._window = timedelta(days=days)

    async def backfill(self, user_id: UUID) -> int:
        """Create the missing matches in one transaction; return how many were created.

        A user without a profile gets none, as in ingest: there is nothing to judge
        against yet. Running it again creates only what is still missing.
        """
        async with self._uow_factory() as uow:
            user = await uow.users.get(user_id)
            if user is None:
                raise NotFoundError("user", str(user_id))
            if not user.is_active or await uow.profiles.get_latest(user_id) is None:
                return 0

            now = self._clock()
            created = 0
            for key in await uow.vacancies.keys_seen_since(
                now - self._window, sources=self._sources
            ):
                if await uow.matches.add_if_absent(
                    Match(user_id=user_id, vacancy_key=key, created_at=now)
                ):
                    created += 1
            await uow.commit()

        return created
