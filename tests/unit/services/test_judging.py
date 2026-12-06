import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from apply_pipeline.domain.criteria import Criterion, CriterionResult, CriterionStatus, Priority
from apply_pipeline.domain.errors import NotFoundError
from apply_pipeline.domain.judge import JudgeFailure, JudgeUsage, JudgeVerdict
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile, WorkFormat
from apply_pipeline.domain.scoring import MatchScore, score_match
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import Language, User
from apply_pipeline.run_context import run_scope
from apply_pipeline.services.judging import JudgingReport, JudgingService

from .fakes import Answer, Decision, FakeJudge, FakeUnitOfWork, Store

USER_ID = UUID("00000000-0000-0000-0000-000000000001")
OTHER_ID = UUID("00000000-0000-0000-0000-000000000002")
CREATED_AT = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 11, 15, 9, 0, tzinfo=UTC)

MET = CriterionStatus.MET
NOT_MET = CriterionStatus.NOT_MET
USAGE = JudgeUsage("gpt-6-luna", 2300, 400, 1500, Decimal("0.0004"))


def _vacancy(external_id: str, description: str = "Python і LLM-агенти.") -> Vacancy:
    return Vacancy(
        source=Source.DJINNI,
        external_id=external_id,
        url=f"https://djinni.co/jobs/{external_id}/",
        title="Junior Python Engineer",
        company="Acme",
        description=description,
        published_at=CREATED_AT,
    )


def _profile(version: int = 1) -> CandidateProfile:
    return CandidateProfile(
        user_id=USER_ID,
        version=version,
        created_at=CREATED_AT,
        desired_roles=("Junior Python Developer",),
        experience_years=0,
        skills=("Python",),
        work_formats=frozenset({WorkFormat.REMOTE}),
        criteria=(
            Criterion("python", "Основна мова Python", Priority.MUST),
            Criterion("no_crypto", "Криптовалюти", Priority.EXCLUDE),
        ),
    )


def _passing() -> JudgeVerdict:
    results = (
        CriterionResult("python", MET, "Python"),
        CriterionResult("no_crypto", NOT_MET, "LLM-агенти"),
    )
    return JudgeVerdict(results, "Python.", "judge_v2", USAGE, None, 0)


def _blocked() -> JudgeVerdict:
    results = (
        CriterionResult("python", MET, "Python"),
        CriterionResult("no_crypto", MET, "LLM-агенти"),
    )
    return JudgeVerdict(results, "Крипта.", "judge_v2", USAGE, None, 0)


UNAVAILABLE = JudgeVerdict((), None, "judge_v2", None, JudgeFailure.UNAVAILABLE, 0)
REJECTED = JudgeVerdict((), None, "judge_v2", None, JudgeFailure.REJECTED, 0)
INVALID_OUTPUT = JudgeVerdict((), None, "judge_v2", USAGE, JudgeFailure.INVALID_OUTPUT, 0)


class World:
    """One store, a judge over it and a service wired to both."""

    def __init__(self, answers: dict[str, Answer], *, language: Language = Language.UK) -> None:
        self.store = Store()
        self.store.users[USER_ID] = User(
            id=USER_ID, email="andrii@example.com", created_at=CREATED_AT, language=language
        )
        self.store.profiles[USER_ID] = _profile()
        for external_id in answers_ids(answers):
            vacancy = _vacancy(external_id)
            self.store.vacancies[vacancy.key] = vacancy
            self.store.add_match(Match(USER_ID, vacancy.key, CREATED_AT))
        self.judge = FakeJudge(self.store, answers)
        self.uows: list[FakeUnitOfWork] = []
        self.service = JudgingService(self._new_uow, self.judge, clock=lambda: NOW)

    def _new_uow(self) -> FakeUnitOfWork:
        uow = FakeUnitOfWork(self.store)
        self.uows.append(uow)
        return uow

    async def run(self, limit: int = 10) -> JudgingReport:
        return await self.service.judge_new_matches(USER_ID, limit=limit)

    def status(self, external_id: str) -> MatchStatus:
        return self.store.match(USER_ID, f"djinni:{external_id}").status


def answers_ids(answers: dict[str, Answer]) -> list[str]:
    return [key.split(":", 1)[1] for key in answers]


async def test_scores_and_statuses_are_stored() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _blocked})

    report = await world.run()

    assert report == JudgingReport(judged=1, filtered_out=1)
    judged = world.store.match(USER_ID, "djinni:1")
    assert judged.status is MatchStatus.JUDGED
    assert judged.score is not None
    assert judged.profile_version == 1
    assert judged.history[-1].changed_at == NOW
    assert world.status("2") is MatchStatus.FILTERED_OUT


async def test_every_decision_is_recorded_with_its_key() -> None:
    world = World({"djinni:1": _passing, "djinni:2": INVALID_OUTPUT})

    await world.run()

    decisions = {decision.vacancy_key: decision for decision in world.store.decisions}
    assert set(decisions) == {"djinni:1", "djinni:2"}
    first = decisions["djinni:1"]
    assert first.profile_version == 1
    assert first.vacancy_hash == _vacancy("1").content_hash
    assert first.decided_at == NOW


async def test_judge_is_called_with_no_transaction_open() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _blocked, "djinni:3": INVALID_OUTPUT})

    await world.run()

    assert world.judge.open_during_calls == [0, 0, 0]


async def test_each_match_is_committed_on_its_own() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _blocked, "djinni:3": INVALID_OUTPUT})

    await world.run()

    # One read transaction without a commit, then one committed transaction per match.
    assert len(world.uows) == 4
    assert world.store.commits == 3
    assert world.store.open_transactions == 0


async def test_crash_keeps_decisions_already_paid_for() -> None:
    def boom() -> JudgeVerdict:
        raise RuntimeError("bug in the judge")

    world = World({"djinni:1": _passing, "djinni:2": boom})

    with pytest.raises(RuntimeError):
        await world.run()

    assert world.status("1") is MatchStatus.JUDGED
    assert [decision.vacancy_key for decision in world.store.decisions] == ["djinni:1"]
    assert world.store.open_transactions == 0


async def test_unavailable_model_stops_the_run() -> None:
    world = World({"djinni:1": _passing, "djinni:2": UNAVAILABLE, "djinni:3": _passing})

    report = await world.run()

    assert report == JudgingReport(judged=1, unavailable=1, stopped_early=True)
    assert [key for key, _ in world.judge.calls] == ["djinni:1", "djinni:2"]
    assert world.status("2") is MatchStatus.NEW
    assert world.status("3") is MatchStatus.NEW
    assert len(world.store.decisions) == 2


async def test_unavailable_is_retried_next_run() -> None:
    answers: dict[str, Answer] = {"djinni:1": UNAVAILABLE}
    world = World(answers)
    await world.run()

    answers["djinni:1"] = _passing
    report = await world.run()

    assert report == JudgingReport(judged=1)
    assert world.status("1") is MatchStatus.JUDGED


async def test_rejected_request_stops_the_run_and_stays_new() -> None:
    world = World({"djinni:1": _passing, "djinni:2": REJECTED, "djinni:3": _passing})

    report = await world.run()

    assert report == JudgingReport(judged=1, rejected=1, stopped_early=True)
    assert [key for key, _ in world.judge.calls] == ["djinni:1", "djinni:2"]
    assert world.status("2") is MatchStatus.NEW
    assert world.status("3") is MatchStatus.NEW
    decisions = {decision.vacancy_key: decision for decision in world.store.decisions}
    assert decisions["djinni:2"].verdict.failure is JudgeFailure.REJECTED


async def test_rejected_is_judged_again_next_run() -> None:
    answers: dict[str, Answer] = {"djinni:1": REJECTED}
    world = World(answers)
    await world.run()

    answers["djinni:1"] = _passing
    report = await world.run()

    assert report == JudgingReport(judged=1)
    assert len(world.judge.calls) == 2
    assert world.status("1") is MatchStatus.JUDGED


async def test_invalid_output_stays_new_and_is_not_paid_again() -> None:
    world = World({"djinni:1": INVALID_OUTPUT})

    first = await world.run()
    second = await world.run()

    assert first == JudgingReport(invalid_output=1)
    # Paid under this key, so no longer due: it does not even take a place.
    assert second == JudgingReport()
    assert len(world.judge.calls) == 1
    assert world.status("1") is MatchStatus.NEW


async def test_changed_vacancy_text_is_judged_again() -> None:
    answers: dict[str, Answer] = {"djinni:1": INVALID_OUTPUT}
    world = World(answers)
    await world.run()

    vacancy = world.store.vacancies["djinni:1"]
    world.store.vacancies["djinni:1"] = replace(vacancy, description="Новий текст: Python.")
    answers["djinni:1"] = _passing
    report = await world.run()

    assert report == JudgingReport(judged=1)
    assert len(world.judge.calls) == 2


async def test_new_profile_version_is_judged_again() -> None:
    answers: dict[str, Answer] = {"djinni:1": INVALID_OUTPUT}
    world = World(answers)
    await world.run()

    world.store.profiles[USER_ID] = _profile(version=2)
    answers["djinni:1"] = _passing
    report = await world.run()

    assert report == JudgingReport(judged=1)
    assert world.store.match(USER_ID, "djinni:1").profile_version == 2


async def test_second_run_does_not_pay_again() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _blocked})
    await world.run()

    report = await world.run()

    assert report == JudgingReport()
    assert len(world.judge.calls) == 2
    assert len(world.store.decisions) == 2


async def test_match_judged_meanwhile_by_another_run_is_skipped() -> None:
    world = World({})
    vacancy = _vacancy("1")
    world.store.vacancies[vacancy.key] = vacancy
    world.store.add_match(Match(USER_ID, vacancy.key, CREATED_AT))

    def judged_meanwhile() -> JudgeVerdict:
        # A parallel run finishes first. The D9 lock prevents this; the service must
        # still not overwrite the score or log a second success with the same key.
        other = world.store.match(USER_ID, vacancy.key)
        other.record_score(
            score_match(_profile().criteria, _blocked().results),
            profile_version=1,
            now=NOW - timedelta(seconds=1),
        )
        return _passing()

    world.judge = FakeJudge(world.store, {vacancy.key: judged_meanwhile})
    world.service = JudgingService(world._new_uow, world.judge, clock=lambda: NOW)

    report = await world.run()

    assert report == JudgingReport(skipped=1)
    assert world.status("1") is MatchStatus.FILTERED_OUT
    assert world.store.decisions == []


async def test_failure_is_logged_even_if_the_match_moved_on() -> None:
    world = World({})
    vacancy = _vacancy("1")
    world.store.vacancies[vacancy.key] = vacancy
    world.store.add_match(Match(USER_ID, vacancy.key, CREATED_AT))

    def judged_meanwhile_then_invalid() -> JudgeVerdict:
        other = world.store.match(USER_ID, vacancy.key)
        other.record_score(
            score_match(_profile().criteria, _passing().results),
            profile_version=1,
            now=NOW - timedelta(seconds=1),
        )
        return INVALID_OUTPUT

    world.judge = FakeJudge(world.store, {vacancy.key: judged_meanwhile_then_invalid})
    world.service = JudgingService(world._new_uow, world.judge, clock=lambda: NOW)

    report = await world.run()

    # Failures have no unique key, and the money was spent, so the log keeps it.
    assert report == JudgingReport(invalid_output=1)
    assert world.status("1") is MatchStatus.JUDGED
    assert len(world.store.decisions) == 1


async def test_match_deleted_during_judging_is_skipped() -> None:
    world = World({})
    vacancy = _vacancy("1")
    world.store.vacancies[vacancy.key] = vacancy
    world.store.add_match(Match(USER_ID, vacancy.key, CREATED_AT))

    def deleted_meanwhile() -> JudgeVerdict:
        del world.store.matches[(USER_ID, vacancy.key)]
        return _passing()

    world.judge = FakeJudge(world.store, {vacancy.key: deleted_meanwhile})
    world.service = JudgingService(world._new_uow, world.judge, clock=lambda: NOW)

    report = await world.run()

    assert report == JudgingReport(skipped=1)
    assert world.store.decisions == []


async def test_limit_is_respected() -> None:
    world = World({f"djinni:{n}": _passing for n in range(1, 6)})

    report = await world.run(limit=2)

    assert report == JudgingReport(judged=2, more_due=True)
    assert len(world.judge.calls) == 2


@pytest.mark.parametrize("limit", [0, -1])
async def test_limit_below_one_is_rejected(limit: int) -> None:
    world = World({"djinni:1": _passing})

    with pytest.raises(ValueError, match="limit"):
        await world.run(limit=limit)

    assert world.judge.calls == []


async def test_judge_speaks_the_users_language() -> None:
    world = World({"djinni:1": _passing}, language=Language.EN)

    await world.run()

    assert world.judge.calls == [("djinni:1", Language.EN)]


async def test_without_profile_nothing_is_judged() -> None:
    world = World({"djinni:1": _passing})
    del world.store.profiles[USER_ID]

    report = await world.run()

    assert report == JudgingReport()
    assert world.judge.calls == []


async def test_unknown_user_raises() -> None:
    world = World({})

    with pytest.raises(NotFoundError) as exc_info:
        await world.service.judge_new_matches(OTHER_ID, limit=5)

    assert exc_info.value.entity == "user"


async def test_other_users_matches_are_not_touched() -> None:
    world = World({"djinni:1": _passing})
    world.store.add_match(Match(OTHER_ID, "djinni:1", CREATED_AT))

    await world.run()

    assert world.store.match(OTHER_ID, "djinni:1").status is MatchStatus.NEW


async def test_missing_vacancy_fails_loudly() -> None:
    world = World({"djinni:1": _passing})
    del world.store.vacancies["djinni:1"]

    with pytest.raises(NotFoundError) as exc_info:
        await world.run()

    assert exc_info.value.entity == "vacancy"


async def test_quick_filter_drops_a_match_without_calling_the_judge() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _passing})
    world.store.vacancies["djinni:2"] = replace(_vacancy("2"), location="Remote, US Only")

    report = await world.run()

    assert report == JudgingReport(judged=1, prefiltered=1)
    assert [key for key, _language in world.judge.calls] == ["djinni:1"]
    dropped = world.store.match(USER_ID, "djinni:2")
    assert dropped.status is MatchStatus.FILTERED_OUT
    assert dropped.score is not None
    assert dropped.score.blocked_by == ("filter:region",)
    assert dropped.profile_version == 1
    assert [decision.vacancy_key for decision in world.store.decisions] == ["djinni:1"]


async def test_quick_filter_result_survives_a_judge_crash() -> None:
    def boom() -> JudgeVerdict:
        raise RuntimeError("bug in the judge")

    world = World({"djinni:1": boom, "djinni:2": _passing})
    world.store.vacancies["djinni:2"] = replace(_vacancy("2"), title="Senior Python Engineer")

    with pytest.raises(RuntimeError):
        await world.run()

    assert world.status("2") is MatchStatus.FILTERED_OUT


OLD_SCORE = MatchScore(value=55, blocked_by=(), scored_count=1, unknown_count=0)


def _make_stale(world: World, external_id: str, status: MatchStatus) -> None:
    key = f"djinni:{external_id}"
    world.store.matches[(USER_ID, key)] = Match(
        USER_ID,
        key,
        CREATED_AT,
        status=status,
        score=OLD_SCORE,
        profile_version=1,
        vacancy_changed_at=NOW - timedelta(hours=1),
        score_stale=True,
    )


async def test_stale_score_is_replaced_and_the_users_status_kept() -> None:
    world = World({"djinni:1": _blocked})
    _make_stale(world, "1", MatchStatus.SHORTLISTED)

    report = await world.run()

    assert report == JudgingReport(filtered_out=1, rejudged=1)
    match = world.store.match(USER_ID, "djinni:1")
    assert match.status is MatchStatus.SHORTLISTED
    assert match.score is not None
    assert match.score.is_blocked
    assert not match.score_stale


async def test_stale_judged_match_moves_with_its_new_score() -> None:
    world = World({"djinni:1": _blocked})
    _make_stale(world, "1", MatchStatus.JUDGED)

    await world.run()

    assert world.status("1") is MatchStatus.FILTERED_OUT


async def test_new_matches_go_first_and_stale_ones_take_the_places_left() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _passing, "djinni:3": _passing})
    _make_stale(world, "3", MatchStatus.JUDGED)

    report = await world.run(limit=2)

    assert report == JudgingReport(judged=2, more_due=True)
    assert world.store.match(USER_ID, "djinni:3").score_stale

    report = await world.run(limit=2)

    assert report == JudgingReport(judged=1, rejudged=1)
    assert not world.store.match(USER_ID, "djinni:3").score_stale


async def test_stale_match_failing_a_quick_filter_is_rejudged_for_free() -> None:
    world = World({"djinni:1": _passing})
    _make_stale(world, "1", MatchStatus.JUDGED)
    world.store.vacancies["djinni:1"] = replace(_vacancy("1"), location="Remote, US Only")

    report = await world.run()

    assert report == JudgingReport(prefiltered=1, rejudged=1)
    assert world.judge.calls == []
    assert world.status("1") is MatchStatus.FILTERED_OUT


async def test_archived_vacancies_are_not_judged() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _passing})
    _make_stale(world, "2", MatchStatus.JUDGED)
    world.store.archived["djinni:1"] = NOW
    world.store.archived["djinni:2"] = NOW

    report = await world.run()

    assert report == JudgingReport()
    assert world.judge.calls == []


# --- Block 9: the batch counts model calls only, budgets, run ids and usage logs ---


def _paid_before(world: World, external_id: str, verdict: JudgeVerdict, *, at: datetime) -> None:
    """A decision already in the log, as if an earlier run had paid for it."""
    key = f"djinni:{external_id}"
    world.store.decisions.append(
        Decision(key, verdict, 1, world.store.vacancies[key].content_hash, at, user_id=USER_ID)
    )


def _usage(cost: str) -> JudgeUsage:
    return JudgeUsage("gpt-6-luna", 2300, 400, 1500, Decimal(cost))


async def test_quick_filtered_matches_do_not_take_places_in_the_batch() -> None:
    # Known issue 3: three dropped by code, then two that need the model; a batch of 2.
    answers: dict[str, Answer] = {f"djinni:{n}": _passing for n in range(1, 6)}
    world = World(answers)
    for n in (1, 2, 3):
        world.store.vacancies[f"djinni:{n}"] = replace(_vacancy(str(n)), location="Remote, US Only")

    report = await world.run(limit=2)

    assert report.prefiltered == 3
    assert report.judged == 2
    assert [key for key, _ in world.judge.calls] == ["djinni:4", "djinni:5"]


async def test_invalid_outputs_no_longer_starve_fresh_matches() -> None:
    # Known issue 1 (acceptance criterion 9): five paid failures and a batch of five.
    answers: dict[str, Answer] = {f"djinni:{n}": _passing for n in range(1, 8)}
    world = World(answers)
    for n in range(1, 6):
        _paid_before(world, str(n), INVALID_OUTPUT, at=NOW - timedelta(days=1))

    report = await world.run(limit=5)

    assert report == JudgingReport(judged=2)
    assert [key for key, _ in world.judge.calls] == ["djinni:6", "djinni:7"]


async def test_a_full_batch_says_more_may_be_due() -> None:
    world = World({f"djinni:{n}": _passing for n in range(1, 4)})

    first = await world.run(limit=2)
    second = await world.run(limit=2)

    assert first.more_due
    assert not second.more_due
    assert second.judged == 1


async def test_a_batch_stopped_early_does_not_ask_for_more() -> None:
    world = World({f"djinni:{n}": UNAVAILABLE for n in range(1, 4)})

    report = await world.run(limit=1)

    assert report.stopped_early
    assert not report.more_due


async def test_over_the_users_budget_nothing_is_called_and_matches_stay_new() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _passing})
    world.store.users[USER_ID].monthly_budget_usd = Decimal("0.50")
    _paid_before(world, "1", replace(_passing(), usage=_usage("0.50")), at=NOW)
    # The paid one is under an older profile version, so it is still due.
    world.store.profiles[USER_ID] = _profile(version=2)

    report = await world.run()

    assert report.budget_exhausted
    assert report.stopped_early
    assert not report.more_due
    assert world.judge.calls == []
    assert world.status("1") is MatchStatus.NEW
    assert world.status("2") is MatchStatus.NEW


async def test_the_budget_stops_a_run_in_the_middle() -> None:
    # Each call costs $0.40 and a call is expected to cost that much: one fits in $1.00
    # after $0.40 spent before, the next does not.
    paid = replace(_passing(), usage=_usage("0.40"))
    world = World({f"djinni:{n}": paid for n in range(1, 4)})
    world.store.users[USER_ID].monthly_budget_usd = Decimal("1.00")
    world.store.vacancies["djinni:9"] = _vacancy("9")
    world.store.add_match(Match(USER_ID, "djinni:9", CREATED_AT, status=MatchStatus.DISMISSED))
    _paid_before(world, "9", paid, at=NOW - timedelta(days=1))

    report = await world.run()

    assert report.judged == 1
    assert report.budget_exhausted


async def test_spending_of_last_month_does_not_count() -> None:
    # $5.00 paid in October and a call expected to cost $5.00 (the mean of past calls):
    # with a $6.00 budget it fits only if October does not count.
    world = World({"djinni:1": _passing})
    world.store.users[USER_ID].monthly_budget_usd = Decimal("6.00")
    # 31 October 21:59 UTC is still October in Kyiv (23:59, UTC+2).
    world.store.vacancies["djinni:9"] = _vacancy("9")
    world.store.add_match(Match(USER_ID, "djinni:9", CREATED_AT, status=MatchStatus.DISMISSED))
    _paid_before(
        world,
        "9",
        replace(_passing(), usage=_usage("5.00")),
        at=datetime(2026, 10, 31, 21, 59, tzinfo=UTC),
    )

    report = await world.run()

    assert report.judged == 1
    assert not report.budget_exhausted


async def test_over_the_global_cap_quick_filters_still_run() -> None:
    world = World({"djinni:1": _passing, "djinni:2": _passing})
    world.service = JudgingService(
        world._new_uow, world.judge, clock=lambda: NOW, global_monthly_budget_usd=Decimal("0")
    )
    world.store.vacancies["djinni:2"] = replace(_vacancy("2"), location="Remote, US Only")

    report = await world.run()

    assert report.prefiltered == 1
    assert report.budget_exhausted
    assert world.judge.calls == []
    assert world.status("1") is MatchStatus.NEW
    assert world.status("2") is MatchStatus.FILTERED_OUT


async def test_other_users_spending_counts_against_the_global_cap_only() -> None:
    world = World({"djinni:1": _passing})
    world.service = JudgingService(
        world._new_uow, world.judge, clock=lambda: NOW, global_monthly_budget_usd=Decimal("2.00")
    )
    world.store.decisions.append(
        Decision(
            "djinni:1", replace(_passing(), usage=_usage("2.00")), 1, "x", NOW, user_id=OTHER_ID
        )
    )

    report = await world.run()

    assert report.budget_exhausted
    assert world.judge.calls == []


async def test_decisions_carry_the_run_id() -> None:
    world = World({"djinni:1": _passing, "djinni:2": INVALID_OUTPUT})

    with run_scope("test.judge", run_id="run-1"):
        await world.run()

    assert {decision.run_id for decision in world.store.decisions} == {"run-1"}


async def test_every_call_logs_one_usage_line(caplog: pytest.LogCaptureFixture) -> None:
    world = World({"djinni:1": _passing, "djinni:2": UNAVAILABLE})

    with caplog.at_level(logging.INFO, logger="apply_pipeline.services.judging"):
        await world.run()

    lines = [record for record in caplog.records if record.getMessage() == "llm_usage"]
    assert len(lines) == 2
    ok, down = (vars(record) for record in lines)
    assert ok["outcome"] == "ok"
    assert ok["model"] == "gpt-6-luna"
    assert ok["cost_usd"] == "0.0004"
    assert ok["cache_read_tokens"] == 1500
    assert ok["vacancy_key"] == "djinni:1"
    assert down["outcome"] == "unavailable"
    assert down["cost_usd"] is None
    # Never the vacancy text or the user's e-mail.
    assert all("andrii@example.com" not in str(vars(record)) for record in lines)
    assert all("Python і LLM" not in str(vars(record)) for record in lines)


async def test_due_users_are_those_with_something_to_judge() -> None:
    world = World({"djinni:1": _passing})
    other = User(id=OTHER_ID, email="other@example.com", created_at=CREATED_AT)
    world.store.users[OTHER_ID] = other  # a profile, but nothing due
    world.store.profiles[OTHER_ID] = replace(_profile(), user_id=OTHER_ID)

    assert await world.service.due_users() == [USER_ID]

    await world.run()

    assert await world.service.due_users() == []
