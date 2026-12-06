from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

import celery._state
import pytest
from celery.beat import PersistentScheduler
from celery.schedules import crontab
from pydantic import SecretStr, ValidationError

from apply_pipeline.config import Settings
from apply_pipeline.domain.budget import KYIV
from apply_pipeline.domain.transitions import Source
from apply_pipeline.entrypoints.celery_app import activate, beat_schedule, create_app
from apply_pipeline.entrypoints.jobs import (
    BACKFILL_USER,
    INGEST_SOURCE,
    JUDGE_DUE_USERS,
    JUDGE_USER,
)


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://user:password@127.0.0.1:5433/db",
        "redis_url": "redis://127.0.0.1:6379/0",
        "openai_api_key": SecretStr("sk-test"),
        **overrides,
    }
    return Settings(_env_file=None, **values)


def test_app_is_set_up_so_a_lost_task_runs_again() -> None:
    app = create_app(_settings())

    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_ignore_result is True
    assert str(app.conf.timezone) == "Europe/Kyiv"
    assert app.conf.broker_transport_options == {"visibility_timeout": 3600}
    assert app.conf.accept_content == ["json"]


def test_every_task_is_registered_with_its_hard_limit() -> None:
    app = create_app(_settings())

    assert app.tasks[INGEST_SOURCE].time_limit == 2100
    for name in (JUDGE_DUE_USERS, JUDGE_USER, BACKFILL_USER):
        assert app.tasks[name].time_limit == 1800


def test_sources_are_staggered_and_dcz_runs_on_working_days() -> None:
    schedule = beat_schedule(
        _settings(
            enabled_sources=[Source.DJINNI, Source.DOU, Source.DCZ],
            ingest_schedule_start=time(7, 0),
            ingest_schedule_gap_minutes=15,
            dcz_schedule_time=time(9, 30),
            judge_due_every_minutes=60,
        )
    )

    assert schedule["ingest-djinni"]["schedule"] == crontab(hour=7, minute=0)
    assert schedule["ingest-djinni"]["args"] == ("djinni",)
    assert schedule["ingest-dou"]["schedule"] == crontab(hour=7, minute=15)
    assert schedule["ingest-dcz"]["schedule"] == crontab(hour=9, minute=30, day_of_week="mon-fri")
    assert schedule["judge-due-users"]["schedule"] == timedelta(minutes=60)
    assert {entry["task"] for entry in schedule.values()} == {INGEST_SOURCE, JUDGE_DUE_USERS}


def test_a_schedule_past_midnight_wraps_around() -> None:
    schedule = beat_schedule(
        _settings(
            enabled_sources=[Source.DJINNI, Source.DOU],
            ingest_schedule_start=time(23, 50),
            ingest_schedule_gap_minutes=15,
        )
    )

    assert schedule["ingest-dou"]["schedule"] == crontab(hour=0, minute=5)


def test_disabled_sources_are_not_scheduled() -> None:
    schedule = beat_schedule(_settings(enabled_sources=[Source.DOU]))

    assert set(schedule) == {"ingest-dou", "judge-due-users"}


@pytest.mark.parametrize(
    "overrides",
    [
        # Redis would hand a running task to a second worker.
        {"broker_visibility_timeout_seconds": 2100},
        {"judge_soft_limit_seconds": 1800, "judge_hard_limit_seconds": 1800},
        # A call must end before the task that makes it.
        {"judge_call_timeout_seconds": 1500},
        {"judge_batch_size": 0},
        {"global_monthly_budget_usd": "-1"},
    ],
)
def test_unsafe_job_settings_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _settings(**overrides)


def test_beat_counts_the_schedule_in_kyiv_time_after_reading_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Celery's process-wide app is restored after the test.
    state: Any = celery._state
    monkeypatch.setattr(state, "default_app", state.default_app)
    monkeypatch.setattr(state._tls, "current_app", getattr(state._tls, "current_app", None))
    soon = datetime.now(KYIV) + timedelta(minutes=2)
    app = create_app(
        _settings(enabled_sources=["dou"], ingest_schedule_start=time(soon.hour, soon.minute))
    )
    activate(app)

    scheduler = PersistentScheduler(app, schedule_filename=str(tmp_path / "beat"), lazy=True)
    try:
        scheduler.setup_schedule()
        scheduler.sync()  # the entries are now read back from the file
        entry = scheduler.schedule["ingest-dou"]
        _, seconds_left = entry.is_due()
    finally:
        scheduler.close()

    assert entry.schedule is not None
    assert str(entry.schedule.tz) == "Europe/Kyiv"
    assert seconds_left <= 180  # due in about two minutes, not two or three hours
