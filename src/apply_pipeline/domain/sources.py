"""What a collection run returned, what one link gave, and what storing a vacancy did."""

from dataclasses import dataclass
from enum import StrEnum

from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.transitions import Source


@dataclass(frozen=True, slots=True)
class SourceBatch:
    """Vacancies collected from one source in one run, and how the run went.

    `skipped` counts items the source returned that could not be turned into a
    vacancy (no company, broken date). `errors` holds one line per page that could
    not be fetched or read. `blocked` means the site refused us (403, 429, captcha):
    the run stopped at once, because the polite answer to a refusal is to stop.
    """

    source: Source
    vacancies: tuple[Vacancy, ...]
    skipped: int = 0
    errors: tuple[str, ...] = ()
    blocked: bool = False

    def __post_init__(self) -> None:
        if self.skipped < 0:
            raise ValueError("skipped cannot be negative")

        if any(vacancy.source is not self.source for vacancy in self.vacancies):
            raise ValueError(f"every vacancy must come from {self.source.value}")

    @property
    def is_healthy(self) -> bool:
        """False when the source needs a human: refused, broken pages or nothing at all."""
        return not self.blocked and not self.errors and bool(self.vacancies)


class LinkProblem(StrEnum):
    """Why a vacancy link could not be read; each one has its own message for the user."""

    # Not an http(s) link to a public site (a typo, localhost, a private address).
    UNSUPPORTED_LINK = "unsupported_link"
    # The site refuses automated requests (403, 429, captcha): the user pastes the text.
    BLOCKED = "blocked"
    # The page is gone (404, 410): the vacancy was probably closed.
    NOT_FOUND = "not_found"
    # The page loaded but holds no vacancy we can read: the user pastes the text.
    NO_VACANCY = "no_vacancy"
    # Timeouts, server errors, a page that is too large: worth trying again later.
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class LinkResult:
    """A vacancy read from a link, or the reason it could not be read."""

    vacancy: Vacancy | None = None
    problem: LinkProblem | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        if (self.vacancy is None) == (self.problem is None):
            raise ValueError("a link result has either a vacancy or a problem")

    @classmethod
    def failed(cls, problem: LinkProblem, detail: str) -> "LinkResult":
        return cls(problem=problem, detail=detail)


class UpsertOutcome(StrEnum):
    """What storing one collected vacancy did."""

    # A vacancy we had never seen: users get a new match for it.
    INSERTED = "inserted"
    # Seen before with the same text: only the "last seen" time moves.
    UNCHANGED = "unchanged"
    # Seen before with a different text: stored again, judged matches are marked changed.
    UPDATED = "updated"
