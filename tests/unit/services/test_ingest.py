from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from apply_pipeline.domain.criteria import Criterion, Priority
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile, WorkFormat
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import MatchStatus, Source
from apply_pipeline.domain.user import User
from apply_pipeline.services.ingest import IngestService, SourceIngestReport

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
    return IngestService(lambda: FakeUnitOfWork(store), sources, clock=lambda: NOW), sources


async def test_new_vacancies_become_matches_for_active_users_with_a_profile() -> None:
    store = _store()
    batch = SourceBatch(Source.DJINNI, (_vacancy("1"), _vacancy("2")), skipped=1)
    service, _sources = _service(store, batch)

    [report] = await service.run()

    assert report == SourceIngestReport(Source.DJINNI, inserted=2, matches_created=4, skipped=1)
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

    assert report == SourceIngestReport(Source.DJINNI, unchanged=1)
    assert len(store.matches) == 2


async def test_changed_vacancy_marks_only_judged_matches() -> None:
    store = _store()
    store.vacancies["djinni:1"] = _vacancy("1", title="Old title")
    store.add_match(Match(ANDRII, "djinni:1", CREATED_AT, status=MatchStatus.JUDGED))
    store.add_match(Match(OLHA, "djinni:1", CREATED_AT))
    service, _sources = _service(store, SourceBatch(Source.DJINNI, (_vacancy("1"),)))

    [report] = await service.run()

    assert report == SourceIngestReport(Source.DJINNI, updated=1, matches_marked_changed=1)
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

    assert report == SourceIngestReport(Source.DCZ)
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

    assert replace(report, inserted=0) == SourceIngestReport(Source.DJINNI)
    assert report.inserted == 1
    assert store.matches == {}
