"""What one collection run from a vacancy source returned."""

from dataclasses import dataclass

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
