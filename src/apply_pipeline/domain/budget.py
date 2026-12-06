"""Monthly budgets for paid judge calls.

A month is a calendar month in Kyiv time, the time the users live in. Before a call
the expected cost of that call is checked against what is left; a call is made only
when it fits, so a budget is never knowingly exceeded (a single call may still cost a
little more than expected).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")

# Used while there are no paid calls to learn from, and for a paid call whose price is
# unknown (a model missing from the price list): about twice a gpt-6-luna call.
DEFAULT_CALL_COST = Decimal("0.001")

# How many of the latest paid calls the expected cost is the mean of.
RECENT_CALLS = 50


def month_start(now: datetime, *, tz: ZoneInfo = KYIV) -> datetime:
    """Midnight on the first day of `now`'s month in `tz`, as an aware datetime."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(tz)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def expected_call_cost(recent_costs: Sequence[Decimal]) -> Decimal:
    """The mean of the latest paid calls, or DEFAULT_CALL_COST when there are none."""
    if not recent_costs:
        return DEFAULT_CALL_COST
    return sum(recent_costs, Decimal("0")) / len(recent_costs)


@dataclass(frozen=True, slots=True)
class Budget:
    """A monthly limit and what was spent of it so far."""

    limit: Decimal
    spent: Decimal

    def __post_init__(self) -> None:
        if self.limit < 0 or self.spent < 0:
            raise ValueError("a budget and its spending cannot be negative")

    def allows(self, cost: Decimal) -> bool:
        """Whether a call expected to cost `cost` still fits."""
        return self.spent + cost <= self.limit

    def charge(self, cost: Decimal) -> "Budget":
        return Budget(limit=self.limit, spent=self.spent + cost)
