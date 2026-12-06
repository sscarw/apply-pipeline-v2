from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apply_pipeline.adapters.db.repositories.vacancies import SqlAlchemyVacancyRepository
from apply_pipeline.adapters.db.tables import VacancyRow
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.sources import UpsertOutcome
from apply_pipeline.domain.transitions import Source

from .factories import make_vacancy, reload


async def _count(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(VacancyRow)) or 0


async def test_first_insert_returns_true(vacancies: SqlAlchemyVacancyRepository) -> None:
    assert await vacancies.add_if_absent(make_vacancy()) is True


async def test_repeated_insert_does_not_duplicate(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.add_if_absent(make_vacancy())

    assert await vacancies.add_if_absent(make_vacancy()) is False
    assert await _count(session) == 1


async def test_repeated_insert_keeps_first_version(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.add_if_absent(make_vacancy(title="First title"))
    await vacancies.add_if_absent(make_vacancy(title="Changed title"))
    await reload(session)

    stored = await vacancies.get("djinni:847958")

    assert stored is not None
    assert stored.title == "First title"


async def test_same_external_id_from_other_source_is_another_vacancy(
    vacancies: SqlAlchemyVacancyRepository,
) -> None:
    await vacancies.add_if_absent(make_vacancy())

    assert await vacancies.add_if_absent(make_vacancy(source=Source.DOU)) is True


async def test_get_round_trip(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    vacancy = make_vacancy(location=None, salary_text=None)
    await vacancies.add_if_absent(vacancy)
    await reload(session)

    assert await vacancies.get(vacancy.key) == vacancy


async def test_get_unknown_returns_none(vacancies: SqlAlchemyVacancyRepository) -> None:
    assert await vacancies.get("djinni:does-not-exist") is None


async def test_get_invalid_key_raises(vacancies: SqlAlchemyVacancyRepository) -> None:
    with pytest.raises(InvalidVacancyError):
        await vacancies.get("linkedin:1")


SEEN = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
SEEN_LATER = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


async def _row(session: AsyncSession, external_id: str = "847958") -> VacancyRow:
    await reload(session)
    row = await session.scalar(select(VacancyRow).where(VacancyRow.external_id == external_id))
    assert row is not None
    return row


async def test_upsert_inserts_a_new_vacancy_with_its_hash(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    vacancy = make_vacancy()

    assert await vacancies.upsert(vacancy, seen_at=SEEN) is UpsertOutcome.INSERTED

    row = await _row(session)
    assert row.content_hash == vacancy.content_hash
    assert row.last_seen_at == SEEN
    assert row.archived_at is None


async def test_upsert_of_the_same_text_only_moves_last_seen(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy(), seen_at=SEEN)

    outcome = await vacancies.upsert(make_vacancy(), seen_at=SEEN_LATER)

    assert outcome is UpsertOutcome.UNCHANGED
    assert (await _row(session)).last_seen_at == SEEN_LATER
    assert await _count(session) == 1


async def test_upsert_of_a_changed_text_overwrites_the_vacancy(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy(), seen_at=SEEN)
    changed = make_vacancy(title="Senior Python Engineer", salary_text="$3000")

    outcome = await vacancies.upsert(changed, seen_at=SEEN_LATER)

    assert outcome is UpsertOutcome.UPDATED
    row = await _row(session)
    assert (row.title, row.salary_text) == ("Senior Python Engineer", "$3000")
    assert row.content_hash == changed.content_hash
    assert row.last_seen_at == SEEN_LATER


async def test_upsert_ignores_fields_outside_the_hash(
    vacancies: SqlAlchemyVacancyRepository,
) -> None:
    await vacancies.upsert(make_vacancy(), seen_at=SEEN)
    moved = make_vacancy(url="https://djinni.co/jobs/847958-renamed/")

    assert await vacancies.upsert(moved, seen_at=SEEN_LATER) is UpsertOutcome.UNCHANGED


async def test_upsert_fills_the_hash_of_an_old_row_without_reporting_a_change(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.add_if_absent(make_vacancy(title="Stored before ingest"))
    await session.execute(update(VacancyRow).values(content_hash=None))
    vacancy = make_vacancy()

    assert await vacancies.upsert(vacancy, seen_at=SEEN) is UpsertOutcome.UNCHANGED

    row = await _row(session)
    assert row.content_hash == vacancy.content_hash
    assert row.title == "Python Engineer"


async def test_upsert_brings_an_archived_vacancy_back(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy(), seen_at=SEEN)
    await session.execute(update(VacancyRow).values(archived_at=SEEN))

    await vacancies.upsert(make_vacancy(), seen_at=SEEN_LATER)

    assert (await _row(session)).archived_at is None


async def test_upsert_sees_changes_made_after_the_row_was_loaded(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy(), seen_at=SEEN)
    await vacancies.get("djinni:847958")  # loads the row into the session
    await session.execute(update(VacancyRow).values(content_hash="0" * 64))

    outcome = await vacancies.upsert(make_vacancy(), seen_at=SEEN_LATER)

    assert outcome is UpsertOutcome.UPDATED


async def test_fresh_ids_are_vacancies_of_the_source_checked_since(
    vacancies: SqlAlchemyVacancyRepository,
) -> None:
    await vacancies.upsert(make_vacancy("old"), seen_at=SEEN)
    await vacancies.upsert(make_vacancy("fresh"), seen_at=SEEN_LATER)
    await vacancies.upsert(make_vacancy("other", source=Source.DOU), seen_at=SEEN_LATER)
    await vacancies.add_if_absent(make_vacancy("never-checked"))

    fresh = await vacancies.fresh_external_ids(Source.DJINNI, checked_since=SEEN_LATER)

    assert fresh == frozenset({"fresh"})


async def test_touch_moves_last_seen_and_brings_vacancies_back(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy("1"), seen_at=SEEN)
    await vacancies.upsert(make_vacancy("2"), seen_at=SEEN)
    await session.execute(update(VacancyRow).values(archived_at=SEEN))

    touched = await vacancies.touch(Source.DJINNI, ["1", "404"], seen_at=SEEN_LATER)

    assert touched == 1
    first, second = await _row(session, "1"), await _row(session, "2")
    assert (first.last_seen_at, first.archived_at) == (SEEN_LATER, None)
    assert (second.last_seen_at, second.archived_at) == (SEEN, SEEN)
    # Only a page that was read again counts as checked.
    assert first.content_checked_at == SEEN


async def test_touch_of_nothing_touches_nothing(vacancies: SqlAlchemyVacancyRepository) -> None:
    assert await vacancies.touch(Source.DJINNI, [], seen_at=SEEN) == 0


async def test_archive_takes_only_unseen_vacancies_of_the_source(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy("gone"), seen_at=SEEN)
    await vacancies.upsert(make_vacancy("seen"), seen_at=SEEN_LATER)
    await vacancies.upsert(make_vacancy("gone", source=Source.DOU), seen_at=SEEN)

    archived = await vacancies.archive_unseen(Source.DJINNI, seen_before=SEEN_LATER, now=SEEN_LATER)

    assert archived == 1
    await reload(session)
    rows = {
        (row.source, row.external_id): row.archived_at
        for row in await session.scalars(select(VacancyRow))
    }
    assert rows == {
        (Source.DJINNI.value, "gone"): SEEN_LATER,
        (Source.DJINNI.value, "seen"): None,
        (Source.DOU.value, "gone"): None,
    }
    # Already archived: not archived again.
    assert (
        await vacancies.archive_unseen(Source.DJINNI, seen_before=SEEN_LATER, now=SEEN_LATER) == 0
    )


async def test_keys_seen_since_leave_out_older_and_archived_vacancies(
    vacancies: SqlAlchemyVacancyRepository,
    session: AsyncSession,
) -> None:
    await vacancies.upsert(make_vacancy("old"), seen_at=SEEN)
    await vacancies.upsert(make_vacancy("later"), seen_at=SEEN_LATER)
    await vacancies.upsert(make_vacancy("first"), seen_at=SEEN_LATER - timedelta(hours=1))
    await vacancies.upsert(make_vacancy("archived"), seen_at=SEEN_LATER)
    await session.execute(
        update(VacancyRow).where(VacancyRow.external_id == "archived").values(archived_at=SEEN)
    )

    keys = await vacancies.keys_seen_since(SEEN_LATER - timedelta(hours=1), sources={Source.DJINNI})

    assert keys == ["djinni:first", "djinni:later"]


async def test_keys_seen_since_only_of_the_given_sources(
    vacancies: SqlAlchemyVacancyRepository,
) -> None:
    await vacancies.upsert(make_vacancy("collected"), seen_at=SEEN_LATER)
    await vacancies.upsert(
        make_vacancy("pasted", source=Source.WEB, url="https://example.com/job"),
        seen_at=SEEN_LATER,
    )

    assert await vacancies.keys_seen_since(SEEN, sources={Source.DJINNI}) == ["djinni:collected"]
    assert await vacancies.keys_seen_since(SEEN, sources=set()) == []
