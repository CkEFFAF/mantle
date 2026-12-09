"""Usage limit periods and the decision a limit makes before a call (m27 §4.4)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from decimal import Decimal
from typing import Literal

type Period = Literal["day", "week", "month", "task"]
type Action = Literal["warn", "ask", "pause", "switch"]
type State = Literal["ok", "near", "reached"]
NEAR = Decimal("0.9")


@dataclass(frozen=True, slots=True)
class LimitState:
    spent: Decimal
    amount: Decimal
    state: State

    @property
    def fraction(self) -> Decimal:
        return self.spent / self.amount


def period_bounds(period: Period, now: datetime, zone: tzinfo) -> tuple[datetime, datetime] | None:
    """The calendar period containing ``now`` in the user's time zone; ``task`` has none."""
    if period == "task":
        return None
    local = now.astimezone(zone)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        start, end = midnight, midnight + timedelta(days=1)
    elif period == "week":
        start = midnight - timedelta(days=local.weekday())
        end = start + timedelta(days=7)
    else:
        start = midnight.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    # Re-attach the zone so a daylight-saving change inside the period is respected.
    return (
        start.replace(tzinfo=None).replace(tzinfo=zone),
        end.replace(tzinfo=None).replace(tzinfo=zone),
    )


def state(spent: Decimal, amount: Decimal, estimate: Decimal = Decimal(0)) -> LimitState:
    after = spent + estimate
    if after >= amount:
        found: State = "reached"
    elif after >= amount * NEAR:
        found = "near"
    else:
        found = "ok"
    return LimitState(spent, amount, found)


def blocks(action: Action) -> bool:
    """Whether a reached limit stops the call. ``ask`` pauses until approvals exist (M5)."""
    return action in ("ask", "pause")
