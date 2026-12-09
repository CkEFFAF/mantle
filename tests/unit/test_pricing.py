"""Prices with effective dates, DeepSeek peak hours, and usage limit periods."""

from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from mantle.models.limits import blocks, period_bounds, state
from mantle.models.pricing import (
    PeakSchedule,
    cost,
    hour_bar,
    next_switch,
    parse_prices,
    price_at,
    rate_period,
)

PRICES = [
    {"from": "2026-09-01T00:00:00Z", "currency": "cny", "input": "2", "output": "8",
     "cached_input": "0.2", "off_peak_factor": "0.5"},
    {"from": "2026-01-01T00:00:00Z", "currency": "cny", "input": "4", "output": "16"},
    {"from": "not a date", "currency": "cny", "input": "1", "output": "1"},
    {"from": "2026-01-01T00:00:00Z", "currency": "eur", "input": "1", "output": "1"},
    {"from": "2026-01-01T00:00:00Z", "currency": "usd", "input": "-1", "output": "1"},
    {"from": "2026-01-01T00:00:00", "currency": "usd", "input": "1", "output": "1"},
    "junk",
]  # fmt: skip


def test_malformed_price_entries_are_skipped_and_the_rest_sorted() -> None:
    prices = parse_prices(PRICES)
    assert [p.input for p in prices] == [Decimal(4), Decimal(2)]
    assert prices[0].cached_input == Decimal(4)  # No cached price: cached input costs the same.
    assert prices[0].off_peak_factor == 1


def test_history_is_priced_with_the_entry_in_force_at_the_time() -> None:
    prices = parse_prices(PRICES)
    assert price_at(prices, datetime(2025, 12, 31, tzinfo=UTC)) is None
    assert price_at(prices, datetime(2026, 8, 31, 23, 59, tzinfo=UTC)) == prices[0]
    assert price_at(prices, datetime(2026, 9, 1, tzinfo=UTC)) == prices[1]


@pytest.mark.parametrize(
    ("moment", "period"),
    [
        (datetime(2026, 11, 2, 0, 59, tzinfo=UTC), "off_peak"),  # Monday
        (datetime(2026, 11, 2, 1, 0, tzinfo=UTC), "peak"),
        (datetime(2026, 11, 2, 3, 59, tzinfo=UTC), "peak"),
        (datetime(2026, 11, 2, 4, 0, tzinfo=UTC), "off_peak"),
        (datetime(2026, 11, 2, 6, 0, tzinfo=UTC), "peak"),
        (datetime(2026, 11, 2, 10, 0, tzinfo=UTC), "off_peak"),
        (datetime(2026, 11, 7, 2, 0, tzinfo=UTC), "off_peak"),  # Saturday
        # 09:30 in Shanghai is 01:30 UTC: peak, whatever zone the caller used.
        (datetime(2026, 11, 2, 9, 30, tzinfo=timezone(timedelta(hours=8))), "peak"),
    ],
)
def test_deepseek_peak_boundaries(moment: datetime, period: str) -> None:
    assert rate_period("deepseek", moment) == period
    assert rate_period("openai", moment) == "standard"


def test_holidays_and_schedule_versions() -> None:
    holiday = date(2026, 10, 1)
    schedules = (
        PeakSchedule(date(2026, 1, 1), ((time(1), time(4)),), frozenset({holiday})),
        PeakSchedule(date(2026, 12, 1), ((time(2), time(3)),)),
    )
    assert rate_period("deepseek", datetime(2026, 10, 1, 2, tzinfo=UTC), schedules) == "off_peak"
    assert rate_period("deepseek", datetime(2026, 10, 2, 2, tzinfo=UTC), schedules) == "peak"
    assert rate_period("deepseek", datetime(2026, 12, 1, 1, tzinfo=UTC), schedules) == "off_peak"
    assert rate_period("deepseek", datetime(2025, 12, 1, 2, tzinfo=UTC), schedules) == "standard"


def test_cost_counts_cached_input_and_off_peak_discount() -> None:
    price = parse_prices(PRICES)[1]
    # 600k fresh * 2 + 400k cached * 0.2 + 100k * 8, per million.
    assert cost(price, "peak", 1_000_000, 400_000, 100_000) == Decimal("2.080000")
    assert cost(price, "off_peak", 1_000_000, 400_000, 100_000) == Decimal("1.040000")
    assert cost(price, "standard", 3, 0, 0) == Decimal("0.000006")


def test_period_bounds_follow_the_users_calendar() -> None:
    shanghai = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 11, 4, 18, 30, tzinfo=UTC)  # Thursday 02:30 in Shanghai
    day = period_bounds("day", now, shanghai)
    assert day == (
        datetime(2026, 11, 5, tzinfo=shanghai),
        datetime(2026, 11, 6, tzinfo=shanghai),
    )
    week = period_bounds("week", now, shanghai)
    assert week is not None and week[0] == datetime(2026, 11, 2, tzinfo=shanghai)
    assert week[1] - week[0] == timedelta(days=7)
    month = period_bounds("month", datetime(2026, 12, 31, 12, tzinfo=UTC), UTC)
    assert month == (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    assert period_bounds("task", now, UTC) is None


def test_limit_states_and_actions() -> None:
    assert state(Decimal(1), Decimal(10)).state == "ok"
    assert state(Decimal(9), Decimal(10)).state == "near"
    assert state(Decimal(8), Decimal(10), Decimal(2)).state == "reached"
    assert state(Decimal(5), Decimal(10)).fraction == Decimal("0.5")
    assert [blocks(a) for a in ("warn", "ask", "pause", "switch")] == [False, True, True, False]


def test_next_switch_and_the_hour_bar() -> None:
    assert next_switch("deepseek", datetime(2026, 11, 2, 2, 30, tzinfo=UTC)) == datetime(
        2026, 11, 2, 4, tzinfo=UTC
    )
    assert next_switch("deepseek", datetime(2026, 11, 2, 12, tzinfo=UTC)) == datetime(
        2026, 11, 3, 1, tzinfo=UTC
    )
    # Friday evening: off-peak runs through the weekend to Monday 01:00 UTC.
    assert next_switch("deepseek", datetime(2026, 11, 6, 12, tzinfo=UTC)) == datetime(
        2026, 11, 9, 1, tzinfo=UTC
    )
    assert next_switch("openai", datetime(2026, 11, 2, tzinfo=UTC)) is None
    bar = hour_bar("deepseek", datetime(2026, 11, 2, tzinfo=UTC))
    assert [hour for hour, period in enumerate(bar) if period == "peak"] == [1, 2, 3, 6, 7, 8, 9]
    shanghai = hour_bar("deepseek", datetime(2026, 11, 2, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert [hour for hour, period in enumerate(shanghai) if period == "peak"] == [
        9, 10, 11, 14, 15, 16, 17,
    ]  # fmt: skip
