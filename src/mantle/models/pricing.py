"""Model prices with effective dates and DeepSeek's peak and off-peak hours (m27 §4.2).

Catalog prices are a list of JSON objects, newest last or in any order::

    {"from": "2026-09-01T00:00:00Z", "currency": "cny", "input": "2", "cached_input": "0.2",
     "output": "8", "off_peak_factor": "0.5"}

Amounts are per million tokens. Historical usage is priced with the entry that was in force
at the time of the call.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

type Currency = Literal["usd", "cny"]
type RatePeriod = Literal["standard", "peak", "off_peak"]
_MILLION = Decimal(1_000_000)
_SIX_PLACES = Decimal("0.000001")


@dataclass(frozen=True, slots=True)
class Price:
    effective_from: datetime
    currency: Currency
    input: Decimal
    cached_input: Decimal
    output: Decimal
    off_peak_factor: Decimal = Decimal(1)


@dataclass(frozen=True, slots=True)
class PeakSchedule:
    """Weekday UTC windows that count as peak, from a date on, minus listed holidays."""

    effective_from: date
    windows: tuple[tuple[time, time], ...]
    holidays: frozenset[date] = frozenset()


DEEPSEEK_SCHEDULES: tuple[PeakSchedule, ...] = (
    PeakSchedule(
        date(2026, 1, 1),
        ((time(1), time(4)), (time(6), time(10))),
        # Chinese public holidays are published each year; add them as versioned data.
        frozenset(),
    ),
)


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        found = Decimal(str(value))
    except InvalidOperation:
        return None
    return found if found.is_finite() and found >= 0 else None


def parse_prices(raw: Iterable[object]) -> list[Price]:
    """Read catalog price entries, skipping malformed ones."""
    prices = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            start = datetime.fromisoformat(str(item.get("from")).replace("Z", "+00:00"))
        except ValueError:
            continue
        currency = item.get("currency")
        values = [_decimal(item.get(name)) for name in ("input", "output")]
        cached = _decimal(item.get("cached_input", item.get("input")))
        factor = _decimal(item.get("off_peak_factor", 1))
        if (
            start.utcoffset() is None
            or currency not in ("usd", "cny")
            or None in values
            or cached is None
            or factor is None
        ):
            continue
        prices.append(
            Price(
                start,
                cast(Currency, currency),
                cast(Decimal, values[0]),
                cached,
                cast(Decimal, values[1]),
                factor,
            )
        )
    return sorted(prices, key=lambda price: price.effective_from)


def price_at(prices: Sequence[Price], at: datetime) -> Price | None:
    current = None
    for price in prices:
        if price.effective_from <= at:
            current = price
    return current


def rate_period(
    adapter: str, at: datetime, schedules: Sequence[PeakSchedule] = DEEPSEEK_SCHEDULES
) -> RatePeriod:
    if adapter != "deepseek":
        return "standard"
    moment = at.astimezone(UTC)
    schedule = None
    for candidate in schedules:
        if candidate.effective_from <= moment.date():
            schedule = candidate
    if schedule is None:
        return "standard"
    if moment.weekday() >= 5 or moment.date() in schedule.holidays:
        return "off_peak"
    clock = moment.time()
    peak = any(start <= clock < end for start, end in schedule.windows)
    return "peak" if peak else "off_peak"


def cost(
    price: Price, period: RatePeriod, input_tokens: int, cached_tokens: int, output_tokens: int
) -> Decimal:
    """Estimated cost; ``input_tokens`` includes the cached ones."""
    fresh = max(input_tokens - cached_tokens, 0)
    total = (
        fresh * price.input + cached_tokens * price.cached_input + output_tokens * price.output
    ) / _MILLION
    if period == "off_peak":
        total *= price.off_peak_factor
    return total.quantize(_SIX_PLACES)


def next_switch(
    adapter: str,
    at: datetime,
    schedules: Sequence[PeakSchedule] = DEEPSEEK_SCHEDULES,
    horizon: timedelta = timedelta(days=8),
) -> datetime | None:
    """When the rate period next changes; peak windows start and end on the hour."""
    current = rate_period(adapter, at, schedules)
    if current == "standard":
        return None
    moment = at.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    end = at + horizon
    while moment < end:
        moment += timedelta(hours=1)
        if rate_period(adapter, moment, schedules) != current:
            return moment
    return None


def hour_bar(
    adapter: str,
    day_start: datetime,
    schedules: Sequence[PeakSchedule] = DEEPSEEK_SCHEDULES,
) -> list[RatePeriod]:
    """The rate period of each local hour of a day, from its local midnight."""
    return [
        rate_period(adapter, day_start + timedelta(hours=hour), schedules) for hour in range(24)
    ]
