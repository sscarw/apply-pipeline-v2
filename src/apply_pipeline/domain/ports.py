from datetime import datetime
from decimal import Decimal
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from apply_pipeline.domain.judge import JudgeVerdict
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile
from apply_pipeline.domain.sources import LinkResult, SourceBatch, UpsertOutcome
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import Language, User


class VacancyJudge(Protocol):
    """Judges a vacancy against a candidate profile.

    Services depend on this port rather than on a specific model provider,
    so the judge can be replaced with a fake in tests.

    The judge does not raise for model failures; it returns a verdict with
    fail_open=True and a JudgeFailure telling them apart: UNAVAILABLE (model
    down, free), REJECTED (our request was refused with a 4xx, free, needs a code
    or config fix) and INVALID_OUTPUT (answered and billed, never valid).
    """

    @property
    def prompt_version(self) -> str:
        """Return the prompt version used by this judge."""
        ...

    async def judge(
        self,
        vacancy: Vacancy,
        profile: CandidateProfile,
        *,
        language: Language,
    ) -> JudgeVerdict:
        """Judge a vacancy against the profile and return a structured verdict.

        On UNAVAILABLE, REJECTED or INVALID_OUTPUT, return a verdict with
        fail_open=True instead of raising.
        """
        ...


class VacancySource(Protocol):
    """A site that vacancies are collected from (Djinni, DOU, later work.ua).

    One call fetches everything the source is configured to watch and never
    raises for network or parsing problems: they are reported in the batch, so one
    broken source does not stop the others.
    """

    @property
    def source(self) -> Source:
        """Which source this adapter reads."""
        ...

    async def fetch(self) -> SourceBatch:
        """Collect the current vacancies, without duplicates inside the batch."""
        ...


class VacancyLinkReader(Protocol):
    """Reads one vacancy from a link a user added by hand.

    Never raises for network or parsing problems: they come back as the result's
    problem, so the user can be told what happened and offered to paste the text.
    """

    async def read(self, url: str) -> LinkResult:
        """Fetch the page behind `url` and build the vacancy from it."""
        ...


class VacancyRepository(Protocol):
    """Stores and retrieves vacancies.

    The repository never commits transactions. Transaction boundaries are
    controlled by the caller so multiple operations can be one atomic unit.
    """

    async def add_if_absent(self, vacancy: Vacancy) -> bool:
        """Insert the vacancy if it does not already exist."""
        ...

    async def upsert(self, vacancy: Vacancy, *, seen_at: datetime) -> UpsertOutcome:
        """Store a collected vacancy and record that it was seen at `seen_at`.

        A stored vacancy is overwritten only when its `content_hash` differs. Seeing
        an archived vacancy again brings it back.
        """
        ...

    async def get(self, key: str) -> Vacancy | None:
        """Return a vacancy by its natural key, or None if it does not exist."""
        ...


class UserRepository(Protocol):
    """Stores and retrieves users.

    The repository never commits transactions. Transaction boundaries are
    controlled by the caller so multiple operations can be one atomic unit.
    """

    async def add(self, user: User) -> None:
        """Add a user, raising DuplicateEmailError if the email is occupied."""
        ...

    async def get(self, user_id: UUID) -> User | None:
        """Return a user by id, or None if it does not exist."""
        ...

    async def get_by_email(self, email: str) -> User | None:
        """Return a user by normalized email, or None if it does not exist."""
        ...

    async def list_active(self) -> list[User]:
        """Return every active user, oldest first."""
        ...


class ProfileRepository(Protocol):
    """Stores and retrieves candidate profile versions.

    The repository never commits transactions. Transaction boundaries are
    controlled by the caller so multiple operations can be one atomic unit.
    """

    async def add(self, profile: CandidateProfile) -> None:
        """Add a profile version.

        Raises ProfileVersionConflictError if the version already exists and
        NotFoundError if the user does not exist.
        """
        ...

    async def get_latest(
        self,
        user_id: UUID,
    ) -> CandidateProfile | None:
        """Return the latest profile version for a user, or None."""
        ...

    async def get(
        self,
        user_id: UUID,
        version: int,
    ) -> CandidateProfile | None:
        """Return a specific profile version, or None if it does not exist."""
        ...


class MatchRepository(Protocol):
    """Stores and retrieves vacancy matches for users.

    The repository never commits transactions. Transaction boundaries are
    controlled by the caller so multiple operations can be one atomic unit.
    """

    async def add_if_absent(self, match: Match) -> bool:
        """Insert a new match if absent.

        Raises NotFoundError if the referenced vacancy does not exist.
        """
        ...

    async def get(
        self,
        user_id: UUID,
        vacancy_key: str,
    ) -> Match | None:
        """Return a match by user and vacancy key, or None."""
        ...

    async def save(self, match: Match) -> None:
        """Persist changes to an existing match.

        Raises NotFoundError if the match does not exist.
        """
        ...

    async def list_for_user(
        self,
        user_id: UUID,
        *,
        status: MatchStatus,
        limit: int,
    ) -> list[Match]:
        """Return matches for a user and status, with best scores first."""
        ...

    async def mark_vacancy_changed(self, vacancy_key: str, *, changed_at: datetime) -> int:
        """Mark every match of the vacancy that is past `new` as changed.

        `new` matches are skipped: they have not been judged yet, so the judge will
        read the new text anyway. Returns how many matches were marked.
        """
        ...


class JudgeDecisionLog(Protocol):
    """Keeps every judge call: model, prompt, profile version, tokens and money.

    One decision is identified by the match, the profile version, the prompt
    version and the hash of the vacancy text. The log never commits: the caller
    controls the transaction.
    """

    async def record(
        self,
        match: Match,
        verdict: JudgeVerdict,
        *,
        profile_version: int,
        vacancy_hash: str,
        decided_at: datetime,
    ) -> None:
        """Store a decision, including failed ones.

        Raises NotFoundError if the match is not stored.
        """
        ...

    async def was_attempted(
        self,
        match: Match,
        *,
        profile_version: int,
        prompt_version: str,
        vacancy_hash: str,
    ) -> bool:
        """Tell whether this exact decision was already paid for.

        True for a successful decision and for an INVALID_OUTPUT failure.
        UNAVAILABLE and REJECTED failures cost nothing, so they do not count and
        are retried (REJECTED once the code or config is fixed).
        """
        ...

    async def spent_since(self, user_id: UUID, *, since: datetime) -> Decimal:
        """Return what the user's decisions cost from `since` on, inclusive.

        Decisions whose price is unknown are not included.
        """
        ...


class UnitOfWork(Protocol):
    """One database transaction shared by every repository.

    Use it as `async with uow:`. Nothing is saved unless `commit()` is called; leaving
    the block rolls back whatever was not committed, also on errors. Repositories never
    commit themselves, so the service that owns the unit of work decides what is atomic.
    """

    vacancies: VacancyRepository
    users: UserRepository
    profiles: ProfileRepository
    matches: MatchRepository
    decisions: JudgeDecisionLog

    async def __aenter__(self) -> Self:
        """Open a transaction and create the repositories on top of it."""
        ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Roll back anything not committed and release the connection, always."""
        ...

    async def commit(self) -> None:
        """Make the changes made so far permanent."""
        ...

    async def rollback(self) -> None:
        """Discard the changes made since the last commit."""
        ...
