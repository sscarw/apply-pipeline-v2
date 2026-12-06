"""Judge a user's new matches and store scores, statuses and paid decisions.

New matches come first; the places left in `limit` go to matches whose score is
stale because the vacancy changed (they keep a status the user chose, see
`Match.rescore`). Archived vacancies are not judged.

Every match goes through three phases:

1. read what to judge in one short transaction; a match that fails a quick filter
   (see `prefilter`) is filtered out right there, without a judge call;
2. call the LLM with no transaction open (a call takes seconds, and an open
   transaction would hold a pooled connection all that time);
3. write the decision and the score in a new short transaction, committed per match,
   so a crash in the middle never loses decisions that were already paid for.

The service depends only on domain ports, so tests replace the database and the
judge with fakes.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from apply_pipeline.domain.errors import NotFoundError
from apply_pipeline.domain.judge import JudgeFailure
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.ports import UnitOfWork, VacancyJudge
from apply_pipeline.domain.prefilter import quick_filter
from apply_pipeline.domain.scoring import MatchScore, score_match
from apply_pipeline.domain.transitions import MatchStatus


@dataclass(frozen=True, slots=True)
class JudgingReport:
    """What one run did. An empty report means there was nothing to judge."""

    judged: int = 0
    filtered_out: int = 0
    unavailable: int = 0
    rejected: int = 0
    invalid_output: int = 0
    skipped: int = 0
    # Dropped by a quick filter before the judge: no call, no cost.
    prefiltered: int = 0
    # Stale scores replaced (also counted in judged / filtered_out / prefiltered).
    rejudged: int = 0
    stopped_early: bool = False


@dataclass(frozen=True, slots=True)
class _Work:
    match: Match
    vacancy: Vacancy


class JudgingService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        judge: VacancyJudge,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._uow_factory = uow_factory
        self._judge = judge
        self._clock = clock

    async def judge_new_matches(self, user_id: UUID, *, limit: int) -> JudgingReport:
        if limit < 1:
            raise ValueError("limit must be at least 1")

        judged = filtered_out = unavailable = rejected = invalid_output = skipped = 0
        prefiltered = rejudged = 0
        stopped_early = False

        # Phase 1: read. Domain objects are plain dataclasses, so they stay usable
        # after the session is closed.
        async with self._uow_factory() as uow:
            user = await uow.users.get(user_id)
            if user is None:
                raise NotFoundError("user", str(user_id))

            profile = await uow.profiles.get_latest(user_id)
            if profile is None:
                return JudgingReport()

            # Known issue 1 in PLAN.md: INVALID_OUTPUT matches stay `new` and keep taking
            # places in `limit`; if there are more of them than `limit`, fresh matches stop
            # reaching the judge. Replace with a query for "new matches without a paid attempt".
            new_matches = await uow.matches.list_for_user(
                user_id,
                status=MatchStatus.NEW,
                limit=limit,
                include_archived=False,
            )
            places_left = limit - len(new_matches)
            stale_matches = (
                await uow.matches.list_stale(user_id, limit=places_left) if places_left else []
            )

            work: list[_Work] = []
            for match in [*new_matches, *stale_matches]:
                vacancy = await uow.vacancies.get(match.vacancy_key)
                if vacancy is None:
                    # The foreign key makes this impossible; fail loudly if it happens.
                    raise NotFoundError("vacancy", match.vacancy_key)

                failed_filters = quick_filter(vacancy, profile)
                if failed_filters:
                    blocked = MatchScore(
                        value=0, blocked_by=failed_filters, scored_count=0, unknown_count=0
                    )
                    if match.score_stale:
                        rejudged += 1
                    _apply_score(match, blocked, profile_version=profile.version, now=self._clock())
                    await uow.matches.save(match)
                    prefiltered += 1
                    continue

                if await uow.decisions.was_attempted(
                    match,
                    profile_version=profile.version,
                    prompt_version=self._judge.prompt_version,
                    vacancy_hash=vacancy.content_hash,
                ):
                    skipped += 1
                    continue

                work.append(_Work(match, vacancy))

            # Quick-filter results are final: keep them even if a judge call below fails.
            if prefiltered:
                await uow.commit()

        for item in work:
            # Phase 2: the LLM call, with no transaction open.
            verdict = await self._judge.judge(item.vacancy, profile, language=user.language)

            # Phase 3: write, one transaction per match.
            async with self._uow_factory() as uow:
                # Re-read: the match may have been judged by another run or deleted meanwhile.
                current = await uow.matches.get(user_id, item.match.vacancy_key)
                if current is None:
                    skipped += 1
                    continue

                if verdict.failure is None and not _still_due(item.match, current):
                    # Another run judged it meanwhile (block 9 adds a per-user lock so this is
                    # rare). Its decision with the same key is already logged, and the
                    # unique index would reject a second success, so nothing is written.
                    skipped += 1
                    continue

                now = self._clock()
                # The decision is a record of money spent, so it is stored on every other path.
                await uow.decisions.record(
                    current,
                    verdict,
                    profile_version=profile.version,
                    vacancy_hash=item.vacancy.content_hash,
                    decided_at=now,
                )

                if verdict.failure is JudgeFailure.UNAVAILABLE:
                    # The model is down: the next calls would fail too. Free to retry later.
                    await uow.commit()
                    unavailable += 1
                    stopped_early = True
                    break

                if verdict.failure is JudgeFailure.REJECTED:
                    # Our request was refused (4xx): the next calls would be refused the
                    # same way until code or config is fixed. Free to retry after that.
                    await uow.commit()
                    rejected += 1
                    stopped_early = True
                    break

                if verdict.failure is JudgeFailure.INVALID_OUTPUT:
                    # Paid and unusable: the match stays `new` (or stale) for a manual re-judge.
                    await uow.commit()
                    invalid_output += 1
                    continue

                score = score_match(profile.criteria, verdict.results)
                if current.score_stale:
                    rejudged += 1
                _apply_score(current, score, profile_version=profile.version, now=now)
                await uow.matches.save(current)
                await uow.commit()

                if score.is_blocked:
                    filtered_out += 1
                else:
                    judged += 1

        return JudgingReport(
            judged=judged,
            filtered_out=filtered_out,
            unavailable=unavailable,
            rejected=rejected,
            invalid_output=invalid_output,
            skipped=skipped,
            prefiltered=prefiltered,
            rejudged=rejudged,
            stopped_early=stopped_early,
        )


def _still_due(planned: Match, current: Match) -> bool:
    """Whether the match still needs the score it was sent to the judge for."""
    return current.score_stale if planned.score_stale else current.status is MatchStatus.NEW


def _apply_score(match: Match, score: MatchScore, *, profile_version: int, now: datetime) -> None:
    if match.score_stale:
        match.rescore(score, profile_version=profile_version, now=now)
    else:
        match.record_score(score, profile_version=profile_version, now=now)
