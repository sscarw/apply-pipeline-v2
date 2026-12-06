from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from apply_pipeline.domain.criteria import Criterion, Priority
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile, WorkFormat
from apply_pipeline.domain.scoring import MatchScore
from apply_pipeline.domain.sources import SourceBatch, SourceRun
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import User
from apply_pipeline.run_context import run_scope
from apply_pipeline.services.ingest import IngestService

from .fakes import FakeSource, FakeUnitOfWork, Store

ANDRII = UUID("00000000-0000-0000-0000-000000000001")
OLHA = UUID("00000000-0000-0000-0000-000000000002")
NO_PROFILE = UUID("00000000-0000-0000-0000-000000000003")
INACTIVE = UUID("00000000-0000-0000-0000-000000000004")
CREATED_AT = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def _vacancy(external_id: str, *, source: Source = Source.DJINNI, title: str = "Python") -> Vacancy:
    return Vacancy(
        source=source,
        external_id=external_id,
        url=f"https://example.com/jobs/{external_id}/",
        title=title,
        company="Acme",
        description="Python і FastAPI.",
        published_at=CREATED_AT,
    )


def _profile(user_id: UUID) -> CandidateProfile:
    return CandidateProfile(
        user_id=user_id,
        version=1,
        created_at=CREATED_AT,
        desired_roles=("Junior Python Developer",),
        experience_years=0,
        skills=("Python",),
        work_formats=frozenset({WorkFormat.REMOTE}),
        criteria=(Criterion("python", "Основна мова Python", Priority.MUST),),
    )


def _store() -> Store:
    store = Store()
    for number, user_id in enumerate((ANDRII, OLHA, NO_PROFILE, INACTIVE)):
        store.users[user_id] = User(
            id=user_id,
            email=f"user{number}@example.com",
            created_at=CREATED_AT,
            is_active=user_id != INACTIVE,
        )
    for user_id in (ANDRII, OLHA, INACTIVE):
        store.profiles[user_id] = _profile(user_id)
    return store


def _service(store: Store, *batches: SourceBatch) -> tuple[IngestService, list[FakeSource]]:
    sources = [FakeSource(store, batch) for batch in batches]
    service = IngestService(
        lambda: FakeUnitOfWork(store),
        sources,
        clock=lambda: NOW,
        archive_after_days=30,
        details_fresh_days=7,
    )
    return service, sources


def _run(source: Source, **counts: int) -> SourceRun:
    return SourceRun(source, started_at=NOW, finished_at=NOW, **counts)  # type: ignore[arg-type]


async def test_new_vacancies_become_matches_for_active_users_with_a_profile() -> None:
    store = _store()
    batch = SourceBatch(Source.DJINNI, (_vacancy("1"), _vacancy("2")), skipped=1)
    service, _sources = _service(store, batch)

    [report] = await service.run()

    assert report == _run(Source.DJINNI, inserted=2, matches_created=4, skipped=1)
    assert report.is_healthy
    assert set(store.matches) == {
        (user_id, key) for user_id in (ANDRII, OLHA) for key in ("djinni:1", "djinni:2")
    }
    assert all(match.status is MatchStatus.NEW for match in store.matches.values())
    assert store.last_seen == {"djinni:1": NOW, "djinni:2": NOW}
    assert store.commits == 1


async def test_second_run_with_the_same_vacancies_changes_nothing() -> None:
    store = _store()
    batch = SourceBatch(Source.DJINNI, (_vacancy("1"),))
    service, _sources = _service(store, batch)
    await service.run()

    [report] = await service.run()

    assert report == _run(Source.DJINNI, unchanged=1)
    assert len(store.matches) == 2


async def test_changed_vacancy_marks_only_judged_matches() -> None:
    store = _store()
    store.vacancies["djinni:1"] = _vacancy("1", title="Old title")
    store.add_match(Match(ANDRII, "djinni:1", CREATED_AT, status=MatchStatus.JUDGED))
    store.add_match(Match(OLHA, "djinni:1", CREATED_AT))
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    [report] = await service.run()

    assert report == _run(Source.DJINNI, updated=1, matches_marked_changed=1)
    assert store.vacancies["djinni:1"].title == "Python"
    assert store.match(ANDRII, "djinni:1").vacancy_changed_at == NOW
    assert store.match(OLHA, "djinni:1").vacancy_changed_at is None


async def test_blocked_source_keeps_what_it_read_and_the_next_source_still_runs() -> None:
    store = _store()
    blocked = SourceBatch(
        Source.HAPPY_MONDAY,
        (_vacancy("7", source=Source.HAPPY_MONDAY),),
        errors=("https://happymonday.ua/jobs/8: blocked (HTTP 429)",),
        blocked=True,
    )
    healthy = SourceBatch(Source.DOU, (_vacancy("9", source=Source.DOU),))
    service, _sources = _service(store, blocked, healthy)

    first, second = await service.run()

    assert first.blocked
    assert first.inserted == 1
    assert not first.is_healthy
    assert second.is_healthy
    assert set(store.vacancies) == {"happy_monday:7", "dou:9"}


async def test_empty_batch_is_not_healthy_and_writes_nothing() -> None:
    store = _store()
    service, _sources = _service(store, SourceBatch(Source.DCZ, ()))

    [report] = await service.run()

    assert report == _run(Source.DCZ)
    assert not report.is_healthy
    assert store.vacancies == {}


async def test_only_the_named_sources_are_fetched() -> None:
    store = _store()
    service, sources = _service(
        store,
        SourceBatch(Source.DJINNI, (_vacancy("1"),)),
        SourceBatch(Source.DOU, (_vacancy("2", source=Source.DOU),)),
    )

    reports = await service.run(frozenset({Source.DOU}))

    assert [report.source for report in reports] == [Source.DOU]
    assert sources[0].open_during_fetch == []
    assert service.sources == (Source.DJINNI, Source.DOU)


async def test_sources_are_fetched_with_no_transaction_open() -> None:
    store = _store()
    service, sources = _service(
        store,
        SourceBatch(Source.DJINNI, (_vacancy("1"),)),
        SourceBatch(Source.DOU, (_vacancy("2", source=Source.DOU),)),
    )

    await service.run()

    assert [source.open_during_fetch for source in sources] == [[0], [0]]
    assert store.open_transactions == 0


async def test_existing_match_is_not_created_twice() -> None:
    store = _store()
    store.add_match(Match(ANDRII, "djinni:1", CREATED_AT))
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    [report] = await service.run()

    assert report.matches_created == 1
    assert store.match(ANDRII, "djinni:1") == Match(ANDRII, "djinni:1", CREATED_AT)


async def test_without_users_vacancies_are_still_stored() -> None:
    store = Store()
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    [report] = await service.run()

    assert replace(report, inserted=0) == _run(Source.DJINNI)
    assert report.inserted == 1
    assert store.matches == {}


async def test_changed_vacancy_makes_a_scored_match_stale() -> None:
    store = _store()
    store.vacancies["djinni:1"] = _vacancy("1", title="Old title")
    score = MatchScore(value=80, blocked_by=(), scored_count=1, unknown_count=0)
    judged = Match(ANDRII, "djinni:1", CREATED_AT)
    judged.record_score(score, profile_version=1, now=CREATED_AT)
    store.add_match(judged)
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    await service.run()

    assert store.match(ANDRII, "djinni:1").score_stale


async def test_every_run_is_logged_in_the_same_transaction() -> None:
    store = _store()
    service, _sources = _service(
        store,
        SourceBatch(Source.DJINNI, (_vacancy("1"),)),
        SourceBatch(Source.DOU, (), errors=("feed is broken",)),
    )

    runs = await service.run()

    assert store.runs == runs
    assert store.commits == 2


async def test_known_ids_are_only_vacancies_read_recently() -> None:
    store = _store()
    store.vacancies["happy_monday:fresh"] = _vacancy("fresh", source=Source.HAPPY_MONDAY)
    store.checked["happy_monday:fresh"] = NOW - timedelta(days=2)
    store.vacancies["happy_monday:old"] = _vacancy("old", source=Source.HAPPY_MONDAY)
    store.checked["happy_monday:old"] = NOW - timedelta(days=8)
    store.vacancies["djinni:other"] = _vacancy("other")
    store.checked["djinni:other"] = NOW
    service, sources = _service(store, SourceBatch(Source.HAPPY_MONDAY, (), seen_ids=("fresh",)))

    await service.run()

    assert sources[0].known_ids == [frozenset({"fresh"})]


async def test_vacancies_listed_without_details_are_marked_seen() -> None:
    store = _store()
    store.vacancies["happy_monday:7"] = _vacancy("7", source=Source.HAPPY_MONDAY)
    store.last_seen["happy_monday:7"] = NOW - timedelta(days=3)
    store.archived["happy_monday:7"] = NOW - timedelta(days=1)
    batch = SourceBatch(Source.HAPPY_MONDAY, (), seen_ids=("7", "not-stored"))
    service, _sources = _service(store, batch)

    [run] = await service.run()

    assert run == _run(Source.HAPPY_MONDAY, seen_without_details=1)
    assert run.is_healthy
    assert store.last_seen["happy_monday:7"] == NOW
    assert "happy_monday:7" not in store.archived


async def test_healthy_run_archives_vacancies_not_seen_for_a_month() -> None:
    store = _store()
    for external_id, days in (("gone", 31), ("recent", 29)):
        store.vacancies[f"djinni:{external_id}"] = _vacancy(external_id)
        store.last_seen[f"djinni:{external_id}"] = NOW - timedelta(days=days)
    store.vacancies["dou:gone"] = _vacancy("gone", source=Source.DOU)
    store.last_seen["dou:gone"] = NOW - timedelta(days=60)
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    [run] = await service.run()

    assert run.archived == 1
    assert set(store.archived) == {"djinni:gone"}


async def test_unhealthy_run_archives_nothing() -> None:
    store = _store()
    store.vacancies["djinni:gone"] = _vacancy("gone")
    store.last_seen["djinni:gone"] = NOW - timedelta(days=31)
    batch = SourceBatch(Source.DJINNI, (_vacancy("1"),), errors=("page 2: HTTP 500",))
    service, _sources = _service(store, batch)

    [run] = await service.run()

    assert run.archived == 0
    assert store.archived == {}


def test_settings_must_make_sense() -> None:
    store = Store()
    for archive_days, fresh_days in ((0, 7), (30, -1)):
        try:
            IngestService(
                lambda: FakeUnitOfWork(store),
                [],
                clock=lambda: NOW,
                archive_after_days=archive_days,
                details_fresh_days=fresh_days,
            )
        except ValueError:
            continue
        raise AssertionError(f"accepted {archive_days=} {fresh_days=}")


async def test_the_run_is_stored_with_the_run_id() -> None:
    store = _store()
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    with run_scope("ingest_source", run_id="task-42"):
        [report] = await service.run()

    assert report.run_id == "task-42"
    assert store.runs[-1].run_id == "task-42"
