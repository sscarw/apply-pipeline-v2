"""The background tasks with fake services, locks and queue: what runs, what is skipped
and what is enqueued next."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from apply_pipeline.domain.criteria import Criterion, Priority
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile, WorkFormat
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import User
from apply_pipeline.entrypoints.jobs import (
    JUDGE_DUE_USERS,
    JUDGE_USER,
    LOCK_MARGIN_SECONDS,
    Jobs,
)
from apply_pipeline.services.backfill import BackfillService
from apply_pipeline.services.ingest import IngestService
from apply_pipeline.services.judging import JudgingService

from ..services.fakes import Answer, FakeJudge, FakeSource, FakeUnitOfWork, Store
from ..services.test_judging import _passing

USER_ID = UUID("00000000-0000-0000-0000-000000000001")
NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


@dataclass
class FakeLocks:
    """Locks in memory; `held` are taken by "another run" before the test starts."""

    held: set[str] = field(default_factory=set)
    taken: list[tuple[str, int]] = field(default_factory=list)

    @asynccontextmanager
    async def hold(self, name: str, *, ttl_seconds: int) -> AsyncIterator[bool]:
        if name in self.held:
            yield False
            return
        self.held.add(name)
        self.taken.append((name, ttl_seconds))
        try:
            yield True
        finally:
            self.held.discard(name)


@dataclass
class Queue:
    """Records what was enqueued and which locks were held at that moment."""

    locks: FakeLocks
    sent: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    held_when_sent: list[set[str]] = field(default_factory=list)

    def __call__(self, name: str, args: tuple[str, ...]) -> None:
        self.sent.append((name, args))
        self.held_when_sent.append(set(self.locks.held))


def _vacancy(external_id: str) -> Vacancy:
    return Vacancy(
        source=Source.DOU,
        external_id=external_id,
        url=f"https://jobs.dou.ua/{external_id}/",
        title="Junior Python Engineer",
        company="Acme",
        description="Python і LLM-агенти.",
        published_at=NOW,
    )


def _store() -> Store:
    store = Store()
    store.users[USER_ID] = User(id=USER_ID, email="me@example.com", created_at=NOW)
    store.profiles[USER_ID] = CandidateProfile(
        user_id=USER_ID,
        version=1,
        created_at=NOW,
        desired_roles=("Junior Python Developer",),
        experience_years=0,
        skills=("Python",),
        work_formats=frozenset({WorkFormat.REMOTE}),
        criteria=(
            Criterion("python", "Основна мова Python", Priority.MUST),
            Criterion("no_crypto", "Криптовалюти", Priority.EXCLUDE),
        ),
    )
    return store


def _jobs(
    store: Store, batch: SourceBatch | None = None, *, batch_size: int = 2
) -> tuple[Jobs, FakeLocks, Queue]:
    locks = FakeLocks()
    queue = Queue(locks)
    answers: dict[str, Answer] = {f"dou:{n}": _passing for n in range(1, 10)}
    jobs = Jobs(
        ingest=IngestService(
            lambda: FakeUnitOfWork(store),
            [FakeSource(store, batch or SourceBatch(Source.DOU, ()))],
            clock=lambda: NOW,
            archive_after_days=30,
            details_fresh_days=7,
        ),
        judging=JudgingService(
            lambda: FakeUnitOfWork(store), FakeJudge(store, answers), clock=lambda: NOW
        ),
        backfill=BackfillService(
            lambda: FakeUnitOfWork(store),
            clock=lambda: NOW,
            days=7,
            sources=set(Source) - {Source.WEB},
        ),
        locks=locks,
        enqueue=queue,
        judge_batch_size=batch_size,
        ingest_hard_limit_seconds=2100,
        judge_hard_limit_seconds=1800,
    )
    return jobs, locks, queue


def _new_matches(store: Store, count: int) -> None:
    for n in range(1, count + 1):
        vacancy = _vacancy(str(n))
        store.vacancies[vacancy.key] = vacancy
        store.add_match(Match(USER_ID, vacancy.key, NOW))


async def test_ingest_with_new_matches_enqueues_judging() -> None:
    store = _store()
    jobs, locks, queue = _jobs(store, SourceBatch(Source.DOU, (_vacancy("1"),)))

    await jobs.ingest_source(Source.DOU)

    assert len(store.runs) == 1
    assert queue.sent == [(JUDGE_DUE_USERS, ())]
    # Enqueued after the lock was released, with a lock that outlives the hard limit.
    assert queue.held_when_sent == [set()]
    assert locks.taken == [("ingest:dou", 2100 + LOCK_MARGIN_SECONDS)]


async def test_ingest_without_new_matches_enqueues_nothing() -> None:
    store = _store()
    jobs, _locks, queue = _jobs(store, SourceBatch(Source.DOU, ()))

    await jobs.ingest_source(Source.DOU)

    assert len(store.runs) == 1
    assert queue.sent == []


async def test_a_busy_source_is_skipped() -> None:
    store = _store()
    jobs, locks, queue = _jobs(store, SourceBatch(Source.DOU, (_vacancy("1"),)))
    locks.held.add("ingest:dou")

    await jobs.ingest_source(Source.DOU)

    assert store.runs == []
    assert queue.sent == []


async def test_a_source_that_is_not_enabled_does_nothing() -> None:
    store = _store()
    jobs, locks, queue = _jobs(store)

    await jobs.ingest_source(Source.DJINNI)

    assert locks.taken == []
    assert store.runs == []


async def test_judge_due_users_enqueues_one_task_per_user_with_work() -> None:
    store = _store()
    _new_matches(store, 1)
    jobs, _locks, queue = _jobs(store)

    await jobs.judge_due_users()

    assert queue.sent == [(JUDGE_USER, (str(USER_ID),))]


async def test_judge_user_chains_batches_until_nothing_is_due() -> None:
    store = _store()
    _new_matches(store, 3)
    jobs, _locks, queue = _jobs(store, batch_size=2)

    await jobs.judge_user(USER_ID)
    assert queue.sent == [(JUDGE_USER, (str(USER_ID),))]
    # The next batch is enqueued only after this one released the user's lock.
    assert queue.held_when_sent == [set()]

    await jobs.judge_user(USER_ID)
    assert len(queue.sent) == 1
    assert all(match.status is MatchStatus.JUDGED for match in store.matches.values())


async def test_a_user_being_judged_is_skipped() -> None:
    store = _store()
    _new_matches(store, 1)
    jobs, locks, queue = _jobs(store)
    locks.held.add(f"judge:{USER_ID}")

    await jobs.judge_user(USER_ID)

    assert store.decisions == []
    assert queue.sent == []


async def test_backfill_enqueues_judging_when_it_created_matches() -> None:
    store = _store()
    vacancy = _vacancy("1")
    store.vacancies[vacancy.key] = vacancy
    store.last_seen[vacancy.key] = NOW
    jobs, _locks, queue = _jobs(store)

    await jobs.backfill_user(USER_ID)
    await jobs.backfill_user(USER_ID)

    assert len(store.matches) == 1
    assert queue.sent == [(JUDGE_USER, (str(USER_ID),))]
