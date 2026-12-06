"""The Celery app: tasks, schedule and the per-process runtime (ADR 11).

Redis is the broker and nothing else: there is no result backend, the database is the
only record of what happened (source runs, decisions). A task is acknowledged when it
finishes (`acks_late`), so a task lost with its worker runs again; the locks and the
decision log keep that from doing work or paying twice.

The services are async and Celery tasks are not: every worker process has one event
loop and one container (database engine, HTTP and Redis clients), made on its first
task and reused by the next ones. Made lazily rather than at start-up, because the
prefork pool forks its processes after start-up and a loop or a connection pool must
never be shared across a fork.
"""

import asyncio
import logging
import os
from collections.abc import Callable, Coroutine
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from celery import Celery, Task
from celery.schedules import crontab
from celery.signals import worker_process_shutdown, worker_shutdown

from apply_pipeline.config import Settings
from apply_pipeline.domain.budget import KYIV
from apply_pipeline.domain.transitions import Source
from apply_pipeline.entrypoints.bootstrap import Container, build_container
from apply_pipeline.entrypoints.jobs import (
    BACKFILL_USER,
    INGEST_SOURCE,
    JUDGE_DUE_USERS,
    JUDGE_USER,
    Jobs,
)
from apply_pipeline.run_context import run_scope

logger = logging.getLogger(__name__)

Work = Callable[[Jobs], Coroutine[Any, Any, None]]


def beat_schedule(settings: Settings) -> dict[str, dict[str, Any]]:
    """Every enabled source once a day, staggered; ДЦЗ on working days; a judging net."""
    schedule: dict[str, dict[str, Any]] = {}

    daily = [source for source in settings.enabled_sources if source is not Source.DCZ]
    first = datetime.combine(date(2000, 1, 1), settings.ingest_schedule_start)
    for number, source in enumerate(daily):
        at = (first + timedelta(minutes=settings.ingest_schedule_gap_minutes * number)).time()
        schedule[f"ingest-{source.value}"] = {
            "task": INGEST_SOURCE,
            "schedule": crontab(hour=at.hour, minute=at.minute),
            "args": (source.value,),
        }

    if Source.DCZ in settings.enabled_sources:
        at = settings.dcz_schedule_time
        schedule["ingest-dcz"] = {
            "task": INGEST_SOURCE,
            "schedule": crontab(hour=at.hour, minute=at.minute, day_of_week="mon-fri"),
            "args": (Source.DCZ.value,),
        }

    schedule["judge-due-users"] = {
        "task": JUDGE_DUE_USERS,
        "schedule": timedelta(minutes=settings.judge_due_every_minutes),
    }
    return schedule


class _Runtime:
    """One event loop and one container per worker process, made on the first task."""

    def __init__(self, settings: Settings, enqueue: Callable[[str, tuple[str, ...]], None]):
        self._settings = settings
        self._enqueue = enqueue
        self._pid: int | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._container: Container | None = None
        self._jobs: Jobs | None = None

    def _ensure(self) -> tuple[asyncio.AbstractEventLoop, Jobs]:
        if self._pid != os.getpid() or self._loop is None or self._jobs is None:
            # A selector loop on every platform: async psycopg cannot run on Windows'
            # default proactor loop.
            self._loop = asyncio.SelectorEventLoop()
            self._container = build_container(self._settings)
            self._jobs = Jobs(
                ingest=self._container.ingest,
                judging=self._container.judging,
                backfill=self._container.backfill,
                locks=self._container.locks,
                enqueue=self._enqueue,
                judge_batch_size=self._settings.judge_batch_size,
                ingest_hard_limit_seconds=self._settings.ingest_hard_limit_seconds,
                judge_hard_limit_seconds=self._settings.judge_hard_limit_seconds,
            )
            self._pid = os.getpid()
        return self._loop, self._jobs

    def run(self, task: Task[Any, Any], soft_limit_seconds: int, work: Work) -> None:
        loop, jobs = self._ensure()
        # The task id is the run id, so Celery's own lines about the task match ours.
        with run_scope(task.name, run_id=task.request.id):
            loop.run_until_complete(_with_deadline(work(jobs), soft_limit_seconds))

    def close(self) -> None:
        if self._pid != os.getpid() or self._loop is None:
            return
        try:
            if self._container is not None:
                self._loop.run_until_complete(self._container.aclose())
        finally:
            self._loop.close()
            self._loop = self._container = self._jobs = None
            self._pid = None


async def _with_deadline(work: Coroutine[Any, Any, None], seconds: int) -> None:
    """The soft time limit, kept by the task itself on every pool and platform.

    Celery's own soft limit works only with the prefork pool and interrupts code at a
    random point; this cancels the work at an `await`, so a transaction is rolled back
    cleanly. What was committed before (each judged match) stays.
    """
    try:
        async with asyncio.timeout(seconds):
            await work
    except TimeoutError:
        logger.error("soft time limit reached, the task stopped", extra={"limit_seconds": seconds})


def create_app(settings: Settings) -> Celery:
    app = Celery("apply_pipeline", broker=str(settings.redis_url), set_as_current=False)
    app.conf.update(
        task_ignore_result=True,
        task_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        # One message at a time: a long ingest must not hold queued tasks hostage.
        worker_prefetch_multiplier=1,
        timezone=str(KYIV),
        enable_utc=True,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": settings.broker_visibility_timeout_seconds},
        worker_hijack_root_logger=False,
        beat_schedule=beat_schedule(settings),
    )

    def enqueue(name: str, args: tuple[str, ...]) -> None:
        app.send_task(name, args=list(args))

    runtime = _Runtime(settings, enqueue)

    # shared=False: a task belongs to this app only. Celery's default adds every task to
    # all apps made later in the process, still bound to the first app's runtime.

    @app.task(
        name=INGEST_SOURCE, bind=True, shared=False, time_limit=settings.ingest_hard_limit_seconds
    )
    def ingest_source(task: Task[Any, Any], source: str) -> None:
        runtime.run(
            task,
            settings.ingest_soft_limit_seconds,
            lambda jobs: jobs.ingest_source(Source(source)),
        )

    @app.task(
        name=JUDGE_DUE_USERS, bind=True, shared=False, time_limit=settings.judge_hard_limit_seconds
    )
    def judge_due_users(task: Task[Any, Any]) -> None:
        runtime.run(task, settings.judge_soft_limit_seconds, lambda jobs: jobs.judge_due_users())

    @app.task(
        name=JUDGE_USER, bind=True, shared=False, time_limit=settings.judge_hard_limit_seconds
    )
    def judge_user(task: Task[Any, Any], user_id: str) -> None:
        runtime.run(
            task, settings.judge_soft_limit_seconds, lambda jobs: jobs.judge_user(UUID(user_id))
        )

    @app.task(
        name=BACKFILL_USER, bind=True, shared=False, time_limit=settings.judge_hard_limit_seconds
    )
    def backfill_user(task: Task[Any, Any], user_id: str) -> None:
        runtime.run(
            task, settings.judge_soft_limit_seconds, lambda jobs: jobs.backfill_user(UUID(user_id))
        )

    def close_runtime(**_: object) -> None:
        runtime.close()

    # Prefork children end with worker_process_shutdown, the solo pool with worker_shutdown.
    worker_process_shutdown.connect(close_runtime, weak=False)
    worker_shutdown.connect(close_runtime, weak=False)
    return app


def activate(app: Celery) -> None:
    """Make `app` the process's Celery app; the worker and beat processes need this.

    Beat keeps its schedule in a shelve file and reads the entries back from it. A
    crontab read back has lost its app and asks Celery for the current one; without
    this that is Celery's default app, which counts in UTC, so a 07:00 Kyiv entry
    would fire at 09:00 or 10:00 Kyiv. `create_app` does not do it itself, so tests can
    make apps without changing the process's state.
    """
    app.set_default()
    app.set_current()
