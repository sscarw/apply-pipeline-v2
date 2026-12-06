"""Judge a user's due matches and store scores, statuses and paid decisions.

Due are `new` matches and matches whose score is stale because the vacancy changed
(they keep a status the user chose, see `Match.rescore`), except those already paid
for under the current key. Archived vacancies are not judged.

`limit` counts model calls only: matches dropped by a quick filter cost nothing and do
not take a place, and neither do matches already paid for.

A run goes through three phases:

1. read what to judge in one short transaction; a match that fails a quick filter
   (see `prefilter`) is filtered out right there, without a judge call;
2. call the LLM with no transaction open (a call takes seconds, and an open
   transaction would hold a pooled connection all that time);
3. write the decision and the score in a new short transaction, committed per match,
   so a crash in the middle never loses decisions that were already paid for.

Before every call the expected cost is checked against the user's monthly budget and
the service's global monthly cap (`domain.budget`); a call that does not fit is not
made and the run stops with `budget_exhausted`. Every call logs one `llm_usage` line.

The service depends only on domain ports, so tests replace the database and the
judge with fakes.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from apply_pipeline.domain.budget import RECENT_CALLS, Budget, expected_call_cost, month_start
from apply_pipeline.domain.errors import NotFoundError
from apply_pipeline.domain.judge import JudgeFailure, JudgeVerdict
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.ports import UnitOfWork, VacancyJudge
from apply_pipeline.domain.prefilter import quick_filter
from apply_pipeline.domain.profile import CandidateProfile
from apply_pipeline.domain.scoring import MatchScore, score_match
from apply_pipeline.domain.transitions import MatchStatus
from apply_pipeline.run_context import current_run_id

logger = logging.getLogger(__name__)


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
    # The next call would not fit the user's budget or the global cap.
    budget_exhausted: bool = False
    # `limit` was reached, so more matches may be due: worth another run.
    more_due: bool = False

    @property
    def model_calls(self) -> int:
        return (
            self.judged
            + self.filtered_out
            + self.unavailable
            + self.rejected
            + (self.invalid_output)
        )


@dataclass(frozen=True, slots=True)
class _Work:
    match: Match
    vacancy: Vacancy


@dataclass(slots=True)
class _Plan:
    """What phase 1 found: the calls to make and the budgets they are made against."""

    work: list[_Work]
    user_budget: Budget
    global_budget: Budget | None
    expected_cost: Decimal
    prefiltered: int = 0
    rejudged: int = 0
    skipped: int = 0


class JudgingService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        judge: VacancyJudge,
        *,
        clock: Callable[[], datetime],
        global_monthly_budget_usd: Decimal | None = None,
    ) -> None:
        if global_monthly_budget_usd is not None and global_monthly_budget_usd < 0:
            raise ValueError("the global monthly budget cannot be negative")
        self._uow_factory = uow_factory
        self._judge = judge
        self._clock = clock
        self._global_budget = global_monthly_budget_usd

    async def due_users(self) -> list[UUID]:
        """Active users with a profile and at least one match due, oldest user first."""
        due: list[UUID] = []
        async with self._uow_factory() as uow:
            for user in await uow.users.list_active():
                profile = await uow.profiles.get_latest(user.id)
                if profile is None:
                    continue
                if await uow.matches.list_due(
                    user.id,
                    profile_version=profile.version,
                    prompt_version=self._judge.prompt_version,
                    limit=1,
                ):
                    due.append(user.id)
        return due

    async def judge_new_matches(self, user_id: UUID, *, limit: int) -> JudgingReport:
        if limit < 1:
            raise ValueError("limit must be at least 1")

        async with self._uow_factory() as uow:
            user = await uow.users.get(user_id)
            if user is None:
                raise NotFoundError("user", str(user_id))

            profile = await uow.profiles.get_latest(user_id)
            if profile is None:
                return JudgingReport()

            plan = await self._plan(uow, user_id, user.monthly_budget_usd, profile, limit)

            # Quick-filter results are final: keep them even if a judge call below fails.
            if plan.prefiltered:
                await uow.commit()

        judged = filtered_out = unavailable = rejected = invalid_output = 0
        skipped, rejudged = plan.skipped, plan.rejudged
        stopped_early = budget_exhausted = False
        user_budget, global_budget = plan.user_budget, plan.global_budget

        for item in plan.work:
            if not user_budget.allows(plan.expected_cost) or (
                global_budget is not None and not global_budget.allows(plan.expected_cost)
            ):
                logger.warning(
                    "budget exhausted, run stopped",
                    extra={
                        "user_id": str(user_id),
                        "user_spent_usd": str(user_budget.spent),
                        "user_budget_usd": str(user_budget.limit),
                        "global_spent_usd": None
                        if global_budget is None
                        else str(global_budget.spent),
                        "expected_call_usd": str(plan.expected_cost),
                    },
                )
                budget_exhausted = stopped_early = True
                break

            # Phase 2: the LLM call, with no transaction open.
            started = time.perf_counter()
            verdict = await self._judge.judge(item.vacancy, profile, language=user.language)
            _log_usage(user_id, item.vacancy.key, verdict, time.perf_counter() - started)

            if verdict.usage is not None:
                # A model the price list does not know yet still counts, at the expected cost.
                cost = verdict.usage.cost_usd
                if cost is None:
                    cost = plan.expected_cost
                user_budget = user_budget.charge(cost)
                if global_budget is not None:
                    global_budget = global_budget.charge(cost)

            # Phase 3: write, one transaction per match.
            async with self._uow_factory() as uow:
                # Re-read: the match may have been judged by another run or deleted meanwhile.
                current = await uow.matches.get(user_id, item.match.vacancy_key)
                if current is None:
                    skipped += 1
                    continue

                if verdict.failure is None and not _still_due(item.match, current):
                    # Another run judged it meanwhile (the per-user lock makes this rare).
                    # Its decision with the same key is already logged, and the unique
                    # index would reject a second success, so nothing is written.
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
                    run_id=current_run_id(),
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
                    # Paid and unusable: not due again under this key, so it no longer
                    # takes a place; it waits for a manual re-judge.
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
            prefiltered=plan.prefiltered,
            rejudged=rejudged,
            stopped_early=stopped_early,
            budget_exhausted=budget_exhausted,
            more_due=len(plan.work) >= limit and not stopped_early,
        )

    async def _plan(
        self,
        uow: UnitOfWork,
        user_id: UUID,
        monthly_budget: Decimal,
        profile: CandidateProfile,
        limit: int,
    ) -> _Plan:
        since = month_start(self._clock())
        user_spent = await uow.decisions.spent_since(user_id, since=since)
        global_budget = None
        if self._global_budget is not None:
            global_budget = Budget(
                limit=self._global_budget,
                spent=await uow.decisions.total_spent_since(since),
            )
        plan = _Plan(
            work=[],
            user_budget=Budget(limit=monthly_budget, spent=user_spent),
            global_budget=global_budget,
            expected_cost=expected_call_cost(await uow.decisions.recent_costs(limit=RECENT_CALLS)),
        )

        # Every match looked at is remembered, so the next page brings only new ones
        # and the loop always ends: each round either finds nothing new and stops, or
        # remembers at least one more match.
        looked_at: set[str] = set()
        while len(plan.work) < limit:
            wanted = len(looked_at) + limit - len(plan.work)
            page = await uow.matches.list_due(
                user_id,
                profile_version=profile.version,
                prompt_version=self._judge.prompt_version,
                limit=wanted,
            )
            for match in page:
                if match.vacancy_key in looked_at or len(plan.work) >= limit:
                    continue
                looked_at.add(match.vacancy_key)
                await self._sort(uow, match, profile, plan)
            if len(page) < wanted:
                break

        return plan

    async def _sort(
        self, uow: UnitOfWork, match: Match, profile: CandidateProfile, plan: _Plan
    ) -> None:
        """Filter the match out by code, skip it as already paid, or plan a judge call."""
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
                plan.rejudged += 1
            _apply_score(match, blocked, profile_version=profile.version, now=self._clock())
            await uow.matches.save(match)
            plan.prefiltered += 1
            return

        # The "due" query already leaves out paid attempts; this check uses the hash
        # computed from the text, so a row stored without a hash is never paid twice.
        if await uow.decisions.was_attempted(
            match,
            profile_version=profile.version,
            prompt_version=self._judge.prompt_version,
            vacancy_hash=vacancy.content_hash,
        ):
            plan.skipped += 1
            return

        plan.work.append(_Work(match, vacancy))


def _log_usage(user_id: UUID, vacancy_key: str, verdict: JudgeVerdict, seconds: float) -> None:
    """One line per judge call: what it cost and how it ended, never the vacancy text."""
    usage = verdict.usage
    logger.info(
        "llm_usage",
        extra={
            "user_id": str(user_id),
            "vacancy_key": vacancy_key,
            "prompt_version": verdict.prompt_version,
            "outcome": "ok" if verdict.failure is None else verdict.failure.value,
            "model": None if usage is None else usage.model_name,
            "input_tokens": 0 if usage is None else usage.input_tokens,
            "output_tokens": 0 if usage is None else usage.output_tokens,
            "cache_read_tokens": 0 if usage is None else usage.cache_read_tokens,
            "cost_usd": None if usage is None or usage.cost_usd is None else str(usage.cost_usd),
            "latency_ms": round(seconds * 1000),
        },
    )


def _still_due(planned: Match, current: Match) -> bool:
    """Whether the match still needs the score it was sent to the judge for."""
    return current.score_stale if planned.score_stale else current.status is MatchStatus.NEW


def _apply_score(match: Match, score: MatchScore, *, profile_version: int, now: datetime) -> None:
    if match.score_stale:
        match.rescore(score, profile_version=profile_version, now=now)
    else:
        match.record_score(score, profile_version=profile_version, now=now)
