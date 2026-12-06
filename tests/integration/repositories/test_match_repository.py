from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apply_pipeline.adapters.db.repositories.decisions import SqlAlchemyJudgeDecisionLog
from apply_pipeline.adapters.db.repositories.matches import SqlAlchemyMatchRepository
from apply_pipeline.adapters.db.repositories.profiles import SqlAlchemyProfileRepository
from apply_pipeline.adapters.db.repositories.users import SqlAlchemyUserRepository
from apply_pipeline.adapters.db.repositories.vacancies import SqlAlchemyVacancyRepository
from apply_pipeline.adapters.db.tables import MatchRow, MatchStatusChangeRow, UserRow, VacancyRow
from apply_pipeline.domain.errors import InvalidMatchError, NotFoundError
from apply_pipeline.domain.judge import JudgeFailure
from apply_pipeline.domain.match import Match
from apply_pipeline.domain.scoring import MatchScore
from apply_pipeline.domain.transitions import MatchStatus
from apply_pipeline.domain.user import User

from .factories import (
    CREATED_AT,
    AddVacancies,
    make_match,
    make_profile,
    make_user,
    make_verdict,
    reload,
)

DAY_2 = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)
DAY_3 = datetime(2026, 9, 3, 12, 0, tzinfo=UTC)


def _score(value: int) -> MatchScore:
    return MatchScore(value=value, blocked_by=(), scored_count=4, unknown_count=1)


async def _count(session: AsyncSession, table: type[MatchRow | MatchStatusChangeRow]) -> int:
    return await session.scalar(select(func.count()).select_from(table)) or 0


async def test_first_insert_returns_true(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")

    assert await matches.add_if_absent(make_match(user.id, key)) is True


async def test_repeated_insert_does_not_duplicate(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    await matches.add_if_absent(make_match(user.id, key))

    assert await matches.add_if_absent(make_match(user.id, key)) is False
    assert await _count(session, MatchRow) == 1


async def test_same_vacancy_for_two_users_is_two_matches(
    matches: SqlAlchemyMatchRepository,
    users: SqlAlchemyUserRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    other = make_user("olena@example.com")
    await users.add(other)
    [key] = await add_vacancies("847958")
    await matches.add_if_absent(make_match(user.id, key))

    assert await matches.add_if_absent(make_match(other.id, key)) is True


async def test_unknown_vacancy_raises_not_found(
    matches: SqlAlchemyMatchRepository,
    user: User,
) -> None:
    with pytest.raises(NotFoundError) as exc_info:
        await matches.add_if_absent(make_match(user.id, "djinni:does-not-exist"))

    assert (exc_info.value.entity, exc_info.value.key) == ("vacancy", "djinni:does-not-exist")


async def test_only_new_matches_can_be_added(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    judged = make_match(user.id, key)
    judged.record_score(_score(80), profile_version=1, now=DAY_2)

    with pytest.raises(InvalidMatchError):
        await matches.add_if_absent(judged)


async def test_get_round_trip(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    match = make_match(user.id, key)
    await matches.add_if_absent(match)
    await reload(session)

    assert await matches.get(user.id, key) == match


async def test_get_missing_returns_none(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")

    assert await matches.get(user.id, key) is None
    assert await matches.get(user.id, "djinni:does-not-exist") is None


async def test_other_users_match_is_invisible(
    matches: SqlAlchemyMatchRepository,
    users: SqlAlchemyUserRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    other = make_user("olena@example.com")
    await users.add(other)
    [key] = await add_vacancies("847958")
    await matches.add_if_absent(make_match(other.id, key))

    assert await matches.get(user.id, key) is None


async def test_save_persists_status_score_and_history(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    await matches.add_if_absent(make_match(user.id, key))
    match = await matches.get(user.id, key)
    assert match is not None

    match.record_score(_score(79), profile_version=2, now=DAY_2)
    match.change_status(MatchStatus.SHORTLISTED, now=DAY_3, reason="looks good")
    await matches.save(match)
    await session.commit()
    await reload(session)

    assert await matches.get(user.id, key) == match
    assert await _count(session, MatchStatusChangeRow) == 2


async def test_saving_again_appends_only_new_history(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    await matches.add_if_absent(make_match(user.id, key))
    match = await matches.get(user.id, key)
    assert match is not None
    match.record_score(_score(79), profile_version=1, now=DAY_2)
    await matches.save(match)
    await reload(session)

    # A fresh copy from the database, as a later request would have.
    match = await matches.get(user.id, key)
    assert match is not None
    match.change_status(MatchStatus.SHORTLISTED, now=DAY_3)
    await matches.save(match)
    await matches.save(match)
    await reload(session)

    stored = await matches.get(user.id, key)
    assert stored is not None
    assert [change.to_status for change in stored.history] == [
        MatchStatus.JUDGED,
        MatchStatus.SHORTLISTED,
    ]
    assert await _count(session, MatchStatusChangeRow) == 2


async def test_save_unknown_match_raises_not_found(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")

    for vacancy_key in (key, "djinni:does-not-exist"):
        with pytest.raises(NotFoundError) as exc_info:
            await matches.save(make_match(user.id, vacancy_key))

        assert exc_info.value.entity == "match"


async def _judged(
    matches: SqlAlchemyMatchRepository,
    user: User,
    key: str,
    score: int | None,
    *,
    created_at: datetime = CREATED_AT,
) -> None:
    await matches.add_if_absent(make_match(user.id, key, created_at=created_at))
    match = await matches.get(user.id, key)
    assert match is not None
    if score is None:
        match.change_status(MatchStatus.JUDGED, now=DAY_2)
    else:
        match.record_score(_score(score), profile_version=1, now=DAY_2)
    await matches.save(match)


def _values(found: list[Match]) -> list[int | None]:
    return [match.score.value if match.score else None for match in found]


async def test_list_puts_best_scores_first_and_unscored_last(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    keys = await add_vacancies("1", "2", "3", "4")
    for key, score in zip(keys, [50, None, 90, 70], strict=True):
        await _judged(matches, user, key, score)
    await reload(session)

    found = await matches.list_for_user(user.id, status=MatchStatus.JUDGED, limit=10)

    assert _values(found) == [90, 70, 50, None]


async def test_list_breaks_ties_by_newest_first(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    older, newer = await add_vacancies("1", "2")
    await _judged(matches, user, older, 80, created_at=CREATED_AT)
    await _judged(matches, user, newer, 80, created_at=CREATED_AT + timedelta(hours=1))
    await reload(session)

    found = await matches.list_for_user(user.id, status=MatchStatus.JUDGED, limit=10)

    assert [match.vacancy_key for match in found] == [newer, older]


async def test_list_respects_limit(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    keys = await add_vacancies("1", "2", "3")
    for key, score in zip(keys, [10, 30, 20], strict=True):
        await _judged(matches, user, key, score)

    found = await matches.list_for_user(user.id, status=MatchStatus.JUDGED, limit=2)

    assert _values(found) == [30, 20]


async def test_list_filters_by_status_and_user(
    matches: SqlAlchemyMatchRepository,
    users: SqlAlchemyUserRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    other = make_user("olena@example.com")
    await users.add(other)
    judged_key, blocked_key, new_key = await add_vacancies("1", "2", "3")
    await _judged(matches, user, judged_key, 60)
    await _judged(matches, other, judged_key, 99)
    await matches.add_if_absent(make_match(user.id, new_key))
    await matches.add_if_absent(make_match(user.id, blocked_key))
    blocked = await matches.get(user.id, blocked_key)
    assert blocked is not None
    blocked.record_score(
        MatchScore(value=0, blocked_by=("no_crypto",), scored_count=1, unknown_count=0),
        profile_version=1,
        now=DAY_2,
    )
    await matches.save(blocked)

    judged = await matches.list_for_user(user.id, status=MatchStatus.JUDGED, limit=10)
    filtered = await matches.list_for_user(user.id, status=MatchStatus.FILTERED_OUT, limit=10)
    new = await matches.list_for_user(user.id, status=MatchStatus.NEW, limit=10)

    assert [match.vacancy_key for match in judged] == [judged_key]
    assert [match.vacancy_key for match in filtered] == [blocked_key]
    assert [match.vacancy_key for match in new] == [new_key]


async def test_deleting_user_removes_their_data_but_keeps_vacancies(
    matches: SqlAlchemyMatchRepository,
    profiles: SqlAlchemyProfileRepository,
    vacancies: SqlAlchemyVacancyRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    await profiles.add(make_profile(user.id))
    await _judged(matches, user, key, 70)
    await reload(session)

    await session.execute(delete(UserRow).where(UserRow.id == user.id))
    await reload(session)

    assert await profiles.get_latest(user.id) is None
    assert await _count(session, MatchRow) == 0
    assert await _count(session, MatchStatusChangeRow) == 0
    assert await vacancies.get(key) is not None


async def test_deleting_vacancy_removes_its_matches(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("847958")
    await _judged(matches, user, key, 70)
    await reload(session)

    await session.execute(delete(VacancyRow).where(VacancyRow.external_id == "847958"))
    await reload(session)

    assert await matches.get(user.id, key) is None
    assert await _count(session, MatchRow) == 0
    assert await _count(session, MatchStatusChangeRow) == 0


async def test_changed_vacancy_marks_judged_matches_but_not_new_ones(
    matches: SqlAlchemyMatchRepository,
    users: SqlAlchemyUserRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    other = make_user("olha@example.com")
    await users.add(other)
    key, other_key = await add_vacancies("1", "2")
    judged = make_match(user.id, key)
    await matches.add_if_absent(judged)
    await matches.add_if_absent(make_match(other.id, key))
    await matches.add_if_absent(make_match(user.id, other_key))
    judged.change_status(MatchStatus.JUDGED, now=DAY_2)
    await matches.save(judged)
    await matches.get(user.id, key)  # loaded rows must see the change too

    marked = await matches.mark_vacancy_changed(key, changed_at=DAY_3)

    assert marked == 1
    stored = await matches.get(user.id, key)
    assert stored is not None
    assert stored.vacancy_changed_at == DAY_3
    await reload(session)
    for user_id, vacancy_key in ((other.id, key), (user.id, other_key)):
        untouched = await matches.get(user_id, vacancy_key)
        assert untouched is not None
        assert untouched.vacancy_changed_at is None


async def test_marking_an_unknown_vacancy_marks_nothing(
    matches: SqlAlchemyMatchRepository,
) -> None:
    assert await matches.mark_vacancy_changed("djinni:404", changed_at=DAY_3) == 0


async def test_changed_badge_round_trips_through_save(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("1")
    match = make_match(user.id, key)
    await matches.add_if_absent(match)
    match.vacancy_changed_at = DAY_2
    await matches.save(match)
    await reload(session)

    stored = await matches.get(user.id, key)

    assert stored is not None
    assert stored.vacancy_changed_at == DAY_2


async def test_new_match_with_a_changed_badge_cannot_be_added(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    [key] = await add_vacancies("1")

    with pytest.raises(InvalidMatchError):
        await matches.add_if_absent(make_match(user.id, key, vacancy_changed_at=DAY_2))


async def test_changed_vacancy_makes_scores_stale_except_after_the_user_applied(
    matches: SqlAlchemyMatchRepository,
    users: SqlAlchemyUserRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    other = make_user("olha@example.com")
    await users.add(other)
    [key] = await add_vacancies("1")
    for owner, status in ((user.id, None), (other.id, MatchStatus.APPLIED)):
        match = make_match(owner, key)
        await matches.add_if_absent(match)
        match.record_score(_score(70), profile_version=1, now=DAY_2)
        if status is not None:
            match.change_status(MatchStatus.SHORTLISTED, now=DAY_2)
            match.change_status(status, now=DAY_2)
        await matches.save(match)

    assert await matches.mark_vacancy_changed(key, changed_at=DAY_3) == 2

    judged, applied = await matches.get(user.id, key), await matches.get(other.id, key)
    assert judged is not None
    assert applied is not None
    assert judged.score_stale
    assert not applied.score_stale
    assert applied.vacancy_changed_at == DAY_3


async def _due(matches: SqlAlchemyMatchRepository, user: User, **key: Any) -> list[str]:
    values: dict[str, Any] = {"profile_version": 1, "prompt_version": "judge_v2", "limit": 10}
    values.update(key)
    return [match.vacancy_key for match in await matches.list_due(user.id, **values)]


async def test_due_are_new_matches_newest_first_then_stale_oldest_change_first(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    keys = await add_vacancies("1", "2", "3", "4", "5", "6")
    # 1 and 2: new, 2 is newer. 3 and 4: stale, 4 changed earlier. 5: judged, not
    # stale. 6: new, but its vacancy is archived.
    for key, created_at in zip(keys, (DAY_2, DAY_3, DAY_2, DAY_2, DAY_2, DAY_2), strict=True):
        await matches.add_if_absent(make_match(user.id, key, created_at=created_at))
    for key, changed_at in ((keys[2], DAY_3), (keys[3], DAY_2), (keys[4], None)):
        match = await matches.get(user.id, key)
        assert match is not None
        match.record_score(_score(70), profile_version=1, now=DAY_2)
        if changed_at is not None:
            match.vacancy_changed_at = changed_at
            match.score_stale = True
        await matches.save(match)
    await session.execute(
        update(VacancyRow).where(VacancyRow.external_id == "6").values(archived_at=DAY_3)
    )

    assert await _due(matches, user) == [keys[1], keys[0], keys[3], keys[2]]
    assert await _due(matches, user, limit=1) == [keys[1]]


@pytest.mark.parametrize(
    ("failure", "due"),
    [
        (None, False),
        (JudgeFailure.INVALID_OUTPUT, False),
        # Free failures are tried again.
        (JudgeFailure.UNAVAILABLE, True),
        (JudgeFailure.REJECTED, True),
    ],
)
async def test_paid_attempts_under_the_current_key_are_not_due(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
    failure: JudgeFailure | None,
    due: bool,
) -> None:
    [key] = await add_vacancies("1")
    match = make_match(user.id, key)
    await matches.add_if_absent(match)
    vacancy = await SqlAlchemyVacancyRepository(session).get(key)
    assert vacancy is not None
    await SqlAlchemyJudgeDecisionLog(session).record(
        match,
        make_verdict(failure),
        profile_version=1,
        vacancy_hash=vacancy.content_hash,
        decided_at=DAY_2,
    )
    await session.flush()

    assert (await _due(matches, user) == [key]) is due


@pytest.mark.parametrize(
    "key",
    [
        {"profile_version": 2},
        {"prompt_version": "judge_v3"},
    ],
)
async def test_a_paid_attempt_under_another_key_is_due_again(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
    key: dict[str, Any],
) -> None:
    [vacancy_key] = await add_vacancies("1")
    match = make_match(user.id, vacancy_key)
    await matches.add_if_absent(match)
    vacancy = await SqlAlchemyVacancyRepository(session).get(vacancy_key)
    assert vacancy is not None
    await SqlAlchemyJudgeDecisionLog(session).record(
        match,
        make_verdict(JudgeFailure.INVALID_OUTPUT),
        profile_version=1,
        vacancy_hash=vacancy.content_hash,
        decided_at=DAY_2,
    )
    await session.flush()

    assert await _due(matches, user, **key) == [vacancy_key]


async def test_a_paid_attempt_on_older_text_is_due_again(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("1")
    match = make_match(user.id, key)
    await matches.add_if_absent(match)
    await SqlAlchemyJudgeDecisionLog(session).record(
        match,
        make_verdict(JudgeFailure.INVALID_OUTPUT),
        profile_version=1,
        vacancy_hash="0" * 64,
        decided_at=DAY_2,
    )
    await session.flush()

    assert await _due(matches, user) == [key]


async def test_due_matches_belong_to_the_user_only(
    matches: SqlAlchemyMatchRepository,
    users: SqlAlchemyUserRepository,
    add_vacancies: AddVacancies,
    user: User,
) -> None:
    [key] = await add_vacancies("1")
    other = make_user("olena@example.com")
    await users.add(other)
    await matches.add_if_absent(make_match(other.id, key))

    assert await _due(matches, user) == []


async def test_new_matches_of_archived_vacancies_can_be_left_out(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    keys = await add_vacancies("1", "2")
    for key in keys:
        await matches.add_if_absent(make_match(user.id, key))
    await session.execute(
        update(VacancyRow).where(VacancyRow.external_id == "2").values(archived_at=DAY_3)
    )

    every = await matches.list_for_user(user.id, status=MatchStatus.NEW, limit=10)
    live = await matches.list_for_user(
        user.id, status=MatchStatus.NEW, limit=10, include_archived=False
    )

    assert {match.vacancy_key for match in every} == set(keys)
    assert [match.vacancy_key for match in live] == [keys[0]]


async def test_stale_score_round_trips_through_save(
    matches: SqlAlchemyMatchRepository,
    add_vacancies: AddVacancies,
    session: AsyncSession,
    user: User,
) -> None:
    [key] = await add_vacancies("1")
    match = make_match(user.id, key)
    await matches.add_if_absent(match)
    match.record_score(_score(70), profile_version=1, now=DAY_2)
    match.score_stale = True
    await matches.save(match)
    await reload(session)

    stored = await matches.get(user.id, key)

    assert stored is not None
    assert stored.score_stale
