"""Collect vacancies from every source, store them and give users new matches.

For each source:

1. read which of its vacancies have fresh details, so a source that needs one
   request per vacancy does not read them again;
2. fetch with no transaction open (a source takes from seconds to minutes);
3. store the batch in one transaction:
   - every vacancy is upserted by its content hash;
   - a new vacancy becomes a `new` match for every active user with a profile;
   - a changed vacancy marks the matches already judged as changed (and stale);
   - vacancies listed without details are marked as seen;
   - after a healthy run, the source's vacancies not seen for a while are archived;
   - the run itself is logged, so a source that keeps failing is noticed.

A source that fails or refuses us is reported and does not stop the others; whatever
it managed to collect before that is still stored. Judging is a separate step.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from apply_pipeline.domain.match import Match
from apply_pipeline.domain.ports import UnitOfWork, VacancySource
from apply_pipeline.domain.sources import SourceBatch, SourceRun, UpsertOutcome
from apply_pipeline.domain.transitions import Source
from apply_pipeline.domain.user import User
from apply_pipeline.run_context import current_run_id

logger = logging.getLogger(__name__)


class IngestService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        sources: Sequence[VacancySource],
        *,
        clock: Callable[[], datetime],
        archive_after_days: int,
        details_fresh_days: int,
    ) -> None:
        if archive_after_days < 1 or details_fresh_days < 0:
            raise ValueError("archive_after_days must be positive, details_fresh_days not negative")
        self._uow_factory = uow_factory
        self._sources = tuple(sources)
        self._clock = clock
        self._archive_after = timedelta(days=archive_after_days)
        self._details_fresh = timedelta(days=details_fresh_days)

    @property
    def sources(self) -> tuple[Source, ...]:
        return tuple(source.source for source in self._sources)

    async def run(self, only: frozenset[Source] = frozenset()) -> list[SourceRun]:
        """Ingest every source, or only those in `only`, one after another."""
        runs: list[SourceRun] = []
        for source in self._sources:
            if only and source.source not in only:
                continue
            started_at = self._clock()
            async with self._uow_factory() as uow:
                known_ids = await uow.vacancies.fresh_external_ids(
                    source.source, checked_since=started_at - self._details_fresh
                )
            batch = await source.fetch(known_ids=known_ids)
            run = await self._store(batch, started_at)
            if not run.is_healthy:
                logger.warning(
                    "source %s needs attention: blocked=%s, %d collected, errors: %s",
                    run.source.value,
                    run.blocked,
                    run.collected,
                    "; ".join(run.errors) or "none",
                )
            runs.append(run)
        return runs

    async def _store(self, batch: SourceBatch, started_at: datetime) -> SourceRun:
        counts = dict.fromkeys(UpsertOutcome, 0)
        matches_created = matches_marked_changed = archived = 0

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

            seen_without_details = await uow.vacancies.touch(
                batch.source, batch.seen_ids, seen_at=now
            )

            # Only a complete run says what is gone: after a refusal or a broken page,
            # unseen vacancies may simply not have been read.
            if batch.is_healthy:
                archived = await uow.vacancies.archive_unseen(
                    batch.source, seen_before=now - self._archive_after, now=now
                )

            run = SourceRun(
                source=batch.source,
                started_at=started_at,
                finished_at=self._clock(),
                inserted=counts[UpsertOutcome.INSERTED],
                updated=counts[UpsertOutcome.UPDATED],
                unchanged=counts[UpsertOutcome.UNCHANGED],
                seen_without_details=seen_without_details,
                archived=archived,
                skipped=batch.skipped,
                matches_created=matches_created,
                matches_marked_changed=matches_marked_changed,
                errors=batch.errors,
                blocked=batch.blocked,
                run_id=current_run_id(),
            )
            await uow.source_runs.record(run)
            await uow.commit()

        return run


async def _users_with_profiles(uow: UnitOfWork) -> list[User]:
    return [
        user
        for user in await uow.users.list_active()
        if await uow.profiles.get_latest(user.id) is not None
    ]
