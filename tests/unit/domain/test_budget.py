from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apply_pipeline.domain.budget import (
    DEFAULT_CALL_COST,
    KYIV,
    Budget,
    expected_call_cost,
    month_start,
)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # Midday in the middle of the month.
        (datetime(2026, 12, 15, 12, 0, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=KYIV)),
        # 30 November 22:30 UTC is already 1 December 00:30 in Kyiv (UTC+2).
        (datetime(2026, 11, 30, 22, 30, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=KYIV)),
        # 31 October 21:59 UTC is still October in Kyiv.
        (datetime(2026, 10, 31, 21, 59, tzinfo=UTC), datetime(2026, 10, 1, tzinfo=KYIV)),
        # Summer time (UTC+3): 31 May 21:30 UTC is 1 June 00:30 in Kyiv.
        (datetime(2026, 5, 31, 21, 30, tzinfo=UTC), datetime(2026, 6, 1, tzinfo=KYIV)),
    ],
)
def test_month_starts_at_midnight_in_kyiv(now: datetime, expected: datetime) -> None:
    start = month_start(now)

    assert start == expected
    assert start.utcoffset() == expected.utcoffset()


def test_month_start_needs_an_aware_time() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        month_start(datetime(2026, 12, 15, 12, 0))


def test_expected_cost_is_the_mean_of_recent_calls() -> None:
    assert expected_call_cost([Decimal("0.0002"), Decimal("0.0006")]) == Decimal("0.0004")


def test_expected_cost_without_history_is_the_default() -> None:
    assert expected_call_cost([]) == DEFAULT_CALL_COST


def test_a_call_that_fits_exactly_is_allowed() -> None:
    budget = Budget(limit=Decimal("1.00"), spent=Decimal("0.99"))

    assert budget.allows(Decimal("0.01"))
    assert not budget.allows(Decimal("0.011"))


def test_charging_adds_to_what_was_spent() -> None:
    budget = Budget(limit=Decimal("1.00"), spent=Decimal("0.20")).charge(Decimal("0.30"))

    assert budget == Budget(limit=Decimal("1.00"), spent=Decimal("0.50"))


def test_a_zero_budget_allows_nothing_that_costs() -> None:
    budget = Budget(limit=Decimal("0"), spent=Decimal("0"))

    assert not budget.allows(DEFAULT_CALL_COST)


@pytest.mark.parametrize(("limit", "spent"), [("-1", "0"), ("1", "-0.01")])
def test_negative_budgets_are_rejected(limit: str, spent: str) -> None:
    with pytest.raises(ValueError, match="negative"):
        Budget(limit=Decimal(limit), spent=Decimal(spent))
