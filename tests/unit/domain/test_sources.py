from datetime import UTC, datetime, timedelta

import pytest

from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import (
    LinkProblem,
    LinkResult,
    SourceBatch,
    SourceRun,
    unhealthy_streak,
)
from apply_pipeline.domain.transitions import Source


def _vacancy(source: Source = Source.DJINNI) -> Vacancy:
    return Vacancy(
        source=source,
        external_id="1",
        url="https://djinni.co/jobs/1/",
        title="Python Developer",
        company="Acme",
        description="Python",
        published_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_batch_with_vacancies_is_healthy() -> None:
    assert SourceBatch(Source.DJINNI, (_vacancy(),)).is_healthy


@pytest.mark.parametrize(
    "batch",
    [
        SourceBatch(Source.DJINNI, ()),
        SourceBatch(Source.DJINNI, (_vacancy(),), errors=("page 2: HTTP 500",)),
        SourceBatch(Source.DJINNI, (_vacancy(),), blocked=True),
    ],
    ids=["empty", "with-errors", "blocked"],
)
def test_batch_that_needs_a_human_is_not_healthy(batch: SourceBatch) -> None:
    assert not batch.is_healthy


def test_vacancy_from_another_source_is_rejected() -> None:
    with pytest.raises(ValueError, match="djinni"):
        SourceBatch(Source.DJINNI, (_vacancy(Source.DOU),))


def test_negative_skipped_is_rejected() -> None:
    with pytest.raises(ValueError, match="skipped"):
        SourceBatch(Source.DJINNI, (), skipped=-1)


def test_link_result_holds_a_vacancy() -> None:
    result = LinkResult(vacancy=_vacancy())

    assert result.problem is None


def test_failed_link_result_holds_the_problem() -> None:
    result = LinkResult.failed(LinkProblem.BLOCKED, "https://work.ua/jobs/1/: blocked")

    assert result.vacancy is None
    assert result.problem is LinkProblem.BLOCKED
    assert result.detail == "https://work.ua/jobs/1/: blocked"


@pytest.mark.parametrize(
    "result",
    [{}, {"vacancy": _vacancy(), "problem": LinkProblem.FAILED}],
    ids=["neither", "both"],
)
def test_link_result_has_exactly_one_of_vacancy_and_problem(result: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="either a vacancy or a problem"):
        LinkResult(**result)  # type: ignore[arg-type]


RUN_AT = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def _source_run(**fields: object) -> SourceRun:
    values: dict[str, object] = {
        "source": Source.HAPPY_MONDAY,
        "started_at": RUN_AT,
        "finished_at": RUN_AT + timedelta(minutes=2),
        "inserted": 1,
    }
    values.update(fields)
    return SourceRun(**values)  # type: ignore[arg-type]


def test_batch_of_only_seen_ids_is_healthy() -> None:
    assert SourceBatch(Source.HAPPY_MONDAY, (), seen_ids=("1",)).is_healthy


def test_run_counts_what_it_collected() -> None:
    run = _source_run(inserted=1, updated=2, unchanged=3, seen_without_details=4, archived=5)

    assert run.collected == 10
    assert run.is_healthy


@pytest.mark.parametrize(
    "fields",
    [{"blocked": True}, {"errors": ("page 2: HTTP 500",)}, {"inserted": 0}],
    ids=["blocked", "errors", "nothing-collected"],
)
def test_run_that_needs_a_human_is_not_healthy(fields: dict[str, object]) -> None:
    assert not _source_run(**fields).is_healthy


@pytest.mark.parametrize(
    "fields",
    [{"finished_at": RUN_AT - timedelta(seconds=1)}, {"archived": -1}, {"inserted": -1}],
    ids=["finished-before-start", "negative-archived", "negative-inserted"],
)
def test_impossible_run_is_rejected(fields: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _source_run(**fields)


def test_unhealthy_streak_counts_from_the_newest_run() -> None:
    bad = _source_run(blocked=True)
    good = _source_run()

    assert unhealthy_streak([bad, bad, good, bad]) == 2
    assert unhealthy_streak([good, bad]) == 0
    assert unhealthy_streak([]) == 0
