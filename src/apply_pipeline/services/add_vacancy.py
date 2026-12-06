"""A user adds a vacancy by hand: by its link, or by pasting its text.

By link, the page is read first (no transaction open) and the vacancy is stored like
a collected one, so a vacancy we also collect stays one vacancy. When a site refuses
us or holds no readable vacancy, the result says why and the UI offers the text form.

By text, the link only gives the vacancy its key (see `VacancyLinkReader.identify`).
A vacancy we already store is never overwritten by a pasted copy: other users'
matches would be marked changed by a difference in formatting.

Either way the user gets a `new` match, judged on the next run like any other.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from apply_pipeline.domain.errors import InvalidVacancyError, NotFoundError
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.ports import UnitOfWork, VacancyLinkReader
from apply_pipeline.domain.sources import LinkProblem, UpsertOutcome

MAX_PASTED_CHARS = 30_000


@dataclass(frozen=True, slots=True)
class AddResult:
    """The stored vacancy and whether the user's match is new, or why nothing was added."""

    vacancy_key: str | None = None
    # False when the user already had this vacancy in their list.
    match_created: bool = False
    outcome: UpsertOutcome | None = None
    problem: LinkProblem | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        if (self.vacancy_key is None) == (self.problem is None):
            raise ValueError("an add result has either a vacancy key or a problem")


class AddVacancyService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        reader: VacancyLinkReader,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._uow_factory = uow_factory
        self._reader = reader
        self._clock = clock

    async def add_by_link(self, user_id: UUID, url: str) -> AddResult:
        # The page is read with no transaction open: it can take seconds.
        result = await self._reader.read(url)
        if result.vacancy is None:
            # LinkResult always has a problem when it has no vacancy.
            return AddResult(problem=result.problem or LinkProblem.FAILED, detail=result.detail)

        vacancy = result.vacancy
        async with self._uow_factory() as uow:
            await _require_user(uow, user_id)
            now = self._clock()
            outcome = await uow.vacancies.upsert(vacancy, seen_at=now)
            if outcome is UpsertOutcome.UPDATED:
                await uow.matches.mark_vacancy_changed(vacancy.key, changed_at=now)
            created = await uow.matches.add_if_absent(Match(user_id, vacancy.key, now))
            await uow.commit()

        return AddResult(vacancy_key=vacancy.key, match_created=created, outcome=outcome)

    async def add_by_text(
        self,
        user_id: UUID,
        *,
        url: str,
        title: str,
        company: str,
        text: str,
        location: str | None = None,
        salary_text: str | None = None,
    ) -> AddResult:
        """Store a pasted vacancy.

        Raises InvalidVacancyError when a field is empty or the text is too long, so
        the form can show what to fix.
        """
        key = self._reader.identify(url)
        if key is None:
            return AddResult(problem=LinkProblem.UNSUPPORTED_LINK, detail="not an http(s) link")
        description = text.strip()
        if not description:
            raise InvalidVacancyError("vacancy text cannot be empty")
        if len(description) > MAX_PASTED_CHARS:
            raise InvalidVacancyError(f"vacancy text is longer than {MAX_PASTED_CHARS} characters")

        source, external_id = key
        now = self._clock()
        vacancy = Vacancy(
            source=source,
            external_id=external_id,
            url=url.strip(),
            title=title.strip(),
            company=company.strip(),
            description=description,
            # The page's own date is unknown; the day it was added is the closest.
            published_at=now,
            location=(location or "").strip() or None,
            salary_text=(salary_text or "").strip() or None,
        )

        async with self._uow_factory() as uow:
            await _require_user(uow, user_id)
            stored = await uow.vacancies.add_if_absent(vacancy)
            created = await uow.matches.add_if_absent(Match(user_id, vacancy.key, now))
            await uow.commit()

        outcome = UpsertOutcome.INSERTED if stored else UpsertOutcome.UNCHANGED
        return AddResult(vacancy_key=vacancy.key, match_created=created, outcome=outcome)


async def _require_user(uow: UnitOfWork, user_id: UUID) -> None:
    if await uow.users.get(user_id) is None:
        raise NotFoundError("user", str(user_id))
