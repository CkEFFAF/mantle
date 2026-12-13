"""Five-field cron in local civil time. All stored deadlines are UTC instants."""

import re
from bisect import bisect_right
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _field(raw: str, lo: int, hi: int, aliases: tuple[str, ...] = ()) -> tuple[int, ...]:
    def number(value: str) -> int:
        if value.lower() in aliases:
            return aliases.index(value.lower()) + lo
        if not re.fullmatch(r"[0-9]{1,2}", value):
            raise ValueError("Invalid cron field")
        return int(value)

    values: set[int] = set()
    for item in raw.split(","):
        span, sep, every = item.partition("/")
        if sep and not re.fullmatch(r"[0-9]{1,2}", every):
            raise ValueError("Invalid cron interval")
        step = int(every) if sep else 1
        if span == "*":
            first, last = lo, hi
        else:
            lower, dash, upper = span.partition("-")
            first = number(lower)
            last = number(upper) if dash else hi if sep else first
        if not lo <= first <= last <= hi or not 1 <= step <= hi - lo + 1:
            raise ValueError("Cron value outside its permitted range")
        values.update(range(first, last + 1, step))
    return tuple(sorted(values))


@dataclass(frozen=True, slots=True)
class Calendar:
    zone: ZoneInfo
    minute: tuple[int, ...]
    hour: tuple[int, ...]
    day: tuple[int, ...]
    month: tuple[int, ...]
    weekday: tuple[int, ...]
    both: bool

    def matches(self, d: date) -> bool:
        if d.month not in self.month:
            return False
        dom = d.day in self.day
        dow = d.isoweekday() % 7 in self.weekday
        return (dom and dow) if self.both else (dom or dow)

    def at(self, instant: datetime, *, previous: bool = False) -> datetime:
        """Strictly next, or the most recent occurrence at or before the bound."""
        instant = instant.astimezone(UTC)
        day = instant.astimezone(self.zone).date()
        delta = timedelta(days=-1 if previous else 1)
        for _ in range(366 * 8 + 1):
            if self.matches(day):
                slots = _slots(self, day)
                offset = bisect_right(slots, instant)
                if previous and offset:
                    return slots[offset - 1]
                if not previous and offset < len(slots):
                    return slots[offset]
            day += delta
        raise ValueError("No valid date matches this schedule")


@lru_cache(maxsize=64)
def _slots(rule: Calendar, day: date) -> tuple[datetime, ...]:
    # Round-trip rejects a spring-forward gap. A repeated autumn wall time
    # names two distinct UTC instants, each with a distinct deduplication key.
    slots = set()
    for h in rule.hour:
        for m in rule.minute:
            for fold in (0, 1):
                wall = datetime(day.year, day.month, day.day, h, m, tzinfo=rule.zone, fold=fold)
                utc = wall.astimezone(UTC)
                if utc.astimezone(rule.zone) == wall:
                    slots.add(utc)
    return tuple(sorted(slots))


@lru_cache(maxsize=1024)
def calendar(expression: str, timezone: str) -> Calendar:
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("Unknown timezone") from exc
    parts = expression.split()
    if len(parts) != 5:
        raise ValueError("Expected five cron fields")
    m, h, dom, month, dow = parts
    months = tuple("jan feb mar apr may jun jul aug sep oct nov dec".split())
    weekdays = tuple("sun mon tue wed thu fri sat".split())
    return Calendar(
        zone,
        _field(m, 0, 59),
        _field(h, 0, 23),
        _field(dom, 1, 31),
        _field(month, 1, 12, months),
        tuple(n % 7 for n in _field(dow, 0, 7, weekdays)),
        dom.startswith("*") or dow.startswith("*"),
    )
