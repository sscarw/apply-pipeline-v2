"""In-memory fakes for the services: a unit of work, a judge and a vacancy source.

Writes are staged and applied only on commit, like a real transaction, so the
tests can see what a crash before commit would lose.
"""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from types import TracebackType
from typing import Self
from uuid import UUID

from apply_pipeline.domain.judge import JudgeFailure, JudgeVerdict
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.ports import (
    JudgeDecisionLog,
    MatchRepository,
    ProfileRepository,
    UserRepository,
    VacancyRepository,
)
from apply_pipeline.domain.profile import CandidateProfile
from apply_pipeline.domain.sources import SourceBatch, UpsertOutcome
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import Language, User


@dataclass(frozen=True, slots=True)
class Decision:
    vacancy_key: str
    verdict: JudgeVerdict
    profile_version: int
    vacancy_hash: str
    decided_at: datetime


@dataclass
class Store:
    users: dict[UUID, User] = field(default_factory=dict)
    profiles: dict[UUID, CandidateProfile] = field(default_factory=dict)
    vacancies: dict[str, Vacancy] = field(default_factory=dict)
    matches: dict[tuple[UUID, str], Match] = field(default_factory=dict)
    decisions: list[Decision] = field(default_factory=list)
    last_seen: dict[str, datetime] = field(default_factory=dict)
    open_transactions: int = 0
    commits: int = 0

    def add_match(self, match: Match) -> None:
        self.matches[(match.user_id, match.vacancy_key)] = match

    def match(self, user_id: UUID, key: str) -> Match:
        return self.matches[(user_id, key)]


Staged = list[Callable[[], None]]


class FakeVacancies:
    def __init__(self, store: Store, staged: Staged) -> None:
        self._store = store
        self._staged = staged

    async def add_if_absent(self, vacancy: Vacancy) -> bool:
        raise NotImplementedError

    async def upsert(self, vacancy: Vacancy, *, seen_at: datetime) -> UpsertOutcome:
        stored = self._store.vacancies.get(vacancy.key)
        if stored is None:
            outcome = UpsertOutcome.INSERTED
        elif stored.content_hash == vacancy.content_hash:
            outcome = UpsertOutcome.UNCHANGED
        else:
            outcome = UpsertOutcome.UPDATED

        saved = deepcopy(vacancy)

        def write() -> None:
            self._store.vacancies[saved.key] = saved
            self._store.last_seen[saved.key] = seen_at

        self._staged.append(write)
        return outcome

    async def get(self, key: str) -> Vacancy | None:
        return self._store.vacancies.get(key)


class FakeUsers:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, user: User) -> None:
        raise NotImplementedError

    async def get(self, user_id: UUID) -> User | None:
        return self._store.users.get(user_id)

    async def get_by_email(self, email: str) -> User | None:
        raise NotImplementedError

    async def list_active(self) -> list[User]:
        users = sorted(self._store.users.values(), key=lambda user: (user.created_at, user.id))
        return [deepcopy(user) for user in users if user.is_active]


class FakeProfiles:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, profile: CandidateProfile) -> None:
        raise NotImplementedError

    async def get_latest(self, user_id: UUID) -> CandidateProfile | None:
        return self._store.profiles.get(user_id)

    async def get(self, user_id: UUID, version: int) -> CandidateProfile | None:
        raise NotImplementedError


class FakeMatches:
    def __init__(self, store: Store, staged: Staged) -> None:
        self._store = store
        self._staged = staged

    async def add_if_absent(self, match: Match) -> bool:
        if (match.user_id, match.vacancy_key) in self._store.matches:
            return False
        saved = deepcopy(match)
        self._staged.append(lambda: self._store.add_match(saved))
        return True

    async def get(self, user_id: UUID, vacancy_key: str) -> Match | None:
        # A copy, like a fresh load: changes reach the store only through save + commit.
        stored = self._store.matches.get((user_id, vacancy_key))
        return deepcopy(stored)

    async def save(self, match: Match) -> None:
        saved = deepcopy(match)
        self._staged.append(lambda: self._store.add_match(saved))

    async def list_for_user(
        self,
        user_id: UUID,
        *,
        status: MatchStatus,
        limit: int,
    ) -> list[Match]:
        found = [
            deepcopy(match)
            for (owner, _), match in self._store.matches.items()
            if owner == user_id and match.status is status
        ]
        return found[:limit]

    async def mark_vacancy_changed(self, vacancy_key: str, *, changed_at: datetime) -> int:
        marked = [
            replace(match, vacancy_changed_at=changed_at)
            for (_, key), match in self._store.matches.items()
            if key == vacancy_key and match.status is not MatchStatus.NEW
        ]

        def write() -> None:
            for match in marked:
                self._store.add_match(match)

        self._staged.append(write)
        return len(marked)


class FakeDecisions:
    def __init__(self, store: Store, staged: Staged) -> None:
        self._store = store
        self._staged = staged

    async def record(
        self,
        match: Match,
        verdict: JudgeVerdict,
        *,
        profile_version: int,
        vacancy_hash: str,
        decided_at: datetime,
    ) -> None:
        decision = Decision(match.vacancy_key, verdict, profile_version, vacancy_hash, decided_at)
        self._staged.append(lambda: self._store.decisions.append(decision))

    async def was_attempted(
        self,
        match: Match,
        *,
        profile_version: int,
        prompt_version: str,
        vacancy_hash: str,
    ) -> bool:
        return any(
            decision.vacancy_key == match.vacancy_key
            and decision.profile_version == profile_version
            and decision.verdict.prompt_version == prompt_version
            and decision.vacancy_hash == vacancy_hash
            and decision.verdict.failure in (None, JudgeFailure.INVALID_OUTPUT)
            for decision in self._store.decisions
        )

    async def spent_since(self, user_id: UUID, *, since: datetime) -> Decimal:
        raise NotImplementedError


class FakeUnitOfWork:
    # Typed as ports, like the real unit of work, so it satisfies the UnitOfWork protocol.
    vacancies: VacancyRepository
    users: UserRepository
    profiles: ProfileRepository
    matches: MatchRepository
    decisions: JudgeDecisionLog

    def __init__(self, store: Store) -> None:
        self._store = store
        self._staged: Staged = []
        self.vacancies = FakeVacancies(store, self._staged)
        self.users = FakeUsers(store)
        self.profiles = FakeProfiles(store)
        self.matches = FakeMatches(store, self._staged)
        self.decisions = FakeDecisions(store, self._staged)

    async def __aenter__(self) -> Self:
        self._store.open_transactions += 1
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.rollback()
        self._store.open_transactions -= 1

    async def commit(self) -> None:
        for write in self._staged:
            write()
        self._staged.clear()
        self._store.commits += 1

    async def rollback(self) -> None:
        self._staged.clear()


Answer = JudgeVerdict | Callable[[], JudgeVerdict]


class FakeJudge:
    """Answers per vacancy key and remembers whether a transaction was open."""

    def __init__(self, store: Store, answers: dict[str, Answer]) -> None:
        self._store = store
        self._answers = answers
        self.calls: list[tuple[str, Language]] = []
        self.open_during_calls: list[int] = []

    @property
    def prompt_version(self) -> str:
        return "judge_v2"

    async def judge(
        self,
        vacancy: Vacancy,
        profile: CandidateProfile,
        *,
        language: Language,
    ) -> JudgeVerdict:
        self.calls.append((vacancy.key, language))
        self.open_during_calls.append(self._store.open_transactions)
        answer = self._answers[vacancy.key]
        return answer() if callable(answer) else answer


class FakeSource:
    """A vacancy source that returns a prepared batch and notes open transactions."""

    def __init__(self, store: Store, batch: SourceBatch) -> None:
        self._store = store
        self.batch = batch
        self.open_during_fetch: list[int] = []

    @property
    def source(self) -> Source:
        return self.batch.source

    async def fetch(self) -> SourceBatch:
        self.open_during_fetch.append(self._store.open_transactions)
        return self.batch
