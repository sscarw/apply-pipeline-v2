"""What each background task does, apart from Celery itself (that is `worker.py`).

Kept apart so tests can run a task with fake services, locks and queue, and so
Celery stays a thin shell: receive a message, run one of these on the process's loop.

A task never trusts that it runs alone. Collection takes a lock per source and
judging a lock per user; a task that finds its lock taken logs it and does nothing,
because the run that holds it does the same work. Follow-up tasks are enqueued only
after the lock is released, so the next run can take it.
"""

import logging
from collections.abc import Callable
from uuid import UUID

from apply_pipeline.domain.ports import Locks
from apply_pipeline.domain.transitions import Source
from apply_pipeline.services.backfill import BackfillService
from apply_pipeline.services.ingest import IngestService
from apply_pipeline.services.judging import JudgingService

logger = logging.getLogger(__name__)

INGEST_SOURCE = "apply_pipeline.ingest_source"
JUDGE_DUE_USERS = "apply_pipeline.judge_due_users"
JUDGE_USER = "apply_pipeline.judge_user"
BACKFILL_USER = "apply_pipeline.backfill_user"

# Sends a task by name with JSON-friendly arguments.
Enqueue = Callable[[str, tuple[str, ...]], None]

# A lock outlives its task's hard time limit by this much, so it never expires while
# the task may still be running, and frees itself soon after a killed task.
LOCK_MARGIN_SECONDS = 60


class Jobs:
    def __init__(
        self,
        *,
        ingest: IngestService,
        judging: JudgingService,
        backfill: BackfillService,
        locks: Locks,
        enqueue: Enqueue,
        judge_batch_size: int,
        ingest_hard_limit_seconds: int,
        judge_hard_limit_seconds: int,
    ) -> None:
        if judge_batch_size < 1:
            raise ValueError("judge_batch_size must be at least 1")
        self._ingest = ingest
        self._judging = judging
        self._backfill = backfill
        self._locks = locks
        self._enqueue = enqueue
        self._batch_size = judge_batch_size
        self._ingest_lock_seconds = ingest_hard_limit_seconds + LOCK_MARGIN_SECONDS
        self._judge_lock_seconds = judge_hard_limit_seconds + LOCK_MARGIN_SECONDS

    async def ingest_source(self, source: Source) -> None:
        """Collect one source; when it brought new or changed matches, judge them."""
        if source not in self._ingest.sources:
            logger.warning("source is not enabled, nothing done", extra={"source": source.value})
            return

        async with self._locks.hold(
            f"ingest:{source.value}", ttl_seconds=self._ingest_lock_seconds
        ) as taken:
            if not taken:
                logger.info(
                    "source is busy with another run, skipped", extra={"source": source.value}
                )
                return
            runs = await self._ingest.run(frozenset({source}))

        for run in runs:
            logger.info(
                "source run finished",
                extra={
                    "source": run.source.value,
                    "healthy": run.is_healthy,
                    "inserted": run.inserted,
                    "updated": run.updated,
                    "unchanged": run.unchanged,
                    "seen_without_details": run.seen_without_details,
                    "archived": run.archived,
                    "skipped": run.skipped,
                    "matches_created": run.matches_created,
                    "matches_marked_changed": run.matches_marked_changed,
                    "blocked": run.blocked,
                    "errors": len(run.errors),
                    "seconds": round((run.finished_at - run.started_at).total_seconds()),
                },
            )

        # The ingest transaction is committed by now, so the judge sees the new matches.
        if any(run.matches_created or run.matches_marked_changed for run in runs):
            self._enqueue(JUDGE_DUE_USERS, ())

    async def judge_due_users(self) -> None:
        """Start one judge_user task for every user with something due."""
        users = await self._judging.due_users()
        for user_id in users:
            self._enqueue(JUDGE_USER, (str(user_id),))
        logger.info("judging enqueued", extra={"users": len(users)})

    async def judge_user(self, user_id: UUID) -> None:
        """Judge one batch of the user's due matches; enqueue the next batch if any is left.

        A long backlog becomes a chain of short tasks instead of one long one, so a
        task never comes near its time limit and other users' tasks get a turn.
        """
        async with self._locks.hold(
            f"judge:{user_id}", ttl_seconds=self._judge_lock_seconds
        ) as taken:
            if not taken:
                logger.info(
                    "user is being judged by another run, skipped", extra={"user_id": str(user_id)}
                )
                return
            report = await self._judging.judge_new_matches(user_id, limit=self._batch_size)

        logger.info(
            "judging finished",
            extra={
                "user_id": str(user_id),
                "model_calls": report.model_calls,
                "judged": report.judged,
                "filtered_out": report.filtered_out,
                "prefiltered": report.prefiltered,
                "unavailable": report.unavailable,
                "rejected": report.rejected,
                "invalid_output": report.invalid_output,
                "skipped": report.skipped,
                "rejudged": report.rejudged,
                "budget_exhausted": report.budget_exhausted,
                "more_due": report.more_due,
            },
        )
        if report.rejected:
            logger.error(
                "the provider rejected our request: check the key, model name and parameters",
                extra={"user_id": str(user_id)},
            )

        if report.more_due:
            self._enqueue(JUDGE_USER, (str(user_id),))

    async def backfill_user(self, user_id: UUID) -> None:
        """Give the user matches for recent vacancies, then judge them."""
        created = await self._backfill.backfill(user_id)
        logger.info(
            "backfill finished", extra={"user_id": str(user_id), "matches_created": created}
        )
        if created:
            self._enqueue(JUDGE_USER, (str(user_id),))
