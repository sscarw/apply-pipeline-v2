"""Collect vacancies from every source, store them and give users new matches.

For each source:

1. fetch with no transaction open (a source takes from seconds to minutes);
2. store the batch in one transaction: every vacancy is upserted by its content
   hash, a new vacancy becomes a `new` match for every active user with a profile,
   and a changed vacancy marks the already judged matches as changed.

A source that fails or refuses us is reported and does not stop the others; whatever
it managed to collect before that is still stored. Judging is a separate step.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from apply_pipeline.domain.match import Match
from apply_pipeline.domain.ports import UnitOfWork, VacancySource
from apply_pipeline.domain.sources import SourceBatch, UpsertOutcome
from apply_pipeline.domain.transitions import Source
from apply_pipeline.domain.user import User


@dataclass(frozen=True, slots=True)
class SourceIngestReport:
    """What one source gave and what storing it did."""

    source: Source
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    matches_created: int = 0
    matches_marked_changed: int = 0
    skipped: int = 0
    errors: tuple[str, ...] = ()
    blocked: bool = False

    @property
    def collected(self) -> int:
        return self.inserted + self.updated + self.unchanged

    @property
    def is_healthy(self) -> bool:
        """False when the source needs a human: refused, broken pages or nothing at all."""
        return not self.blocked and not self.errors and self.collected > 0


class IngestService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        sources: Sequence[VacancySource],
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._uow_factory = uow_factory
        self._sources = tuple(sources)
        self._clock = clock

    @property
    def sources(self) -> tuple[Source, ...]:
        return tuple(source.source for source in self._sources)

    async def run(self, only: frozenset[Source] = frozenset()) -> list[SourceIngestReport]:
        """Ingest every source, or only those in `only`, one after another."""
        reports: list[SourceIngestReport] = []
        for source in self._sources:
            if only and source.source not in only:
                continue
            batch = await source.fetch()
            reports.append(await self._store(batch))
        return reports

    async def _store(self, batch: SourceBatch) -> SourceIngestReport:
        counts = dict.fromkeys(UpsertOutcome, 0)
        matches_created = matches_marked_changed = 0

        async with self._uow_factory() as uow:
            now = self._clock()
            # Read once per batch: users who could be judged right now.
            users = await _users_with_profiles(uow) if batch.vacancies else []

            for vacancy in batch.vacancies:
                outcome = await uow.vacancies.upsert(vacancy, seen_at=now)
                counts[outcome] += 1

                if outcome is UpsertOutcome.INSERTED:
                    for user in users:
                        match = Match(user_id=user.id, vacancy_key=vacancy.key, created_at=now)
                        if await uow.matches.add_if_absent(match):
                            matches_created += 1
                elif outcome is UpsertOutcome.UPDATED:
                    matches_marked_changed += await uow.matches.mark_vacancy_changed(
                        vacancy.key, changed_at=now
                    )

            await uow.commit()

        return SourceIngestReport(
            source=batch.source,
            inserted=counts[UpsertOutcome.INSERTED],
            updated=counts[UpsertOutcome.UPDATED],
            unchanged=counts[UpsertOutcome.UNCHANGED],
            matches_created=matches_created,
            matches_marked_changed=matches_marked_changed,
            skipped=batch.skipped,
            errors=batch.errors,
            blocked=batch.blocked,
        )


async def _users_with_profiles(uow: UnitOfWork) -> list[User]:
    return [
        user
        for user in await uow.users.list_active()
        if await uow.profiles.get_latest(user.id) is not None
    ]
