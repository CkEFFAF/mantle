"""Circuit breakers and token buckets for model bindings."""

from datetime import UTC, datetime, timedelta

import pytest

from mantle.core.fakes import FakeClock
from mantle.models.health import CircuitBreaker, HealthBoard, RateLimitWait, TokenBucket


def test_five_failures_in_a_row_open_the_breaker_for_thirty_seconds() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock)
    for _ in range(4):
        assert breaker.allow()
        breaker.record(False)
        clock.advance(timedelta(seconds=25))  # Spread out: the rate rule never sees four.
    assert breaker.state == "closed"
    breaker.record(False)
    assert breaker.state == "open" and not breaker.allow()
    clock.advance(timedelta(seconds=30))
    assert breaker.state == "half_open"
    assert breaker.allow() and not breaker.allow()  # One probe only.
    breaker.record(False)
    assert breaker.state == "open"
    clock.advance(timedelta(seconds=30))
    assert breaker.allow()
    breaker.record(True)
    assert breaker.state == "closed" and breaker.allow()


def test_more_than_half_failing_within_a_minute_opens_the_breaker() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock)
    for ok in (True, False, True, False):
        breaker.record(ok)
    assert breaker.state == "closed"  # Exactly half is not more than half.
    breaker.record(False)
    assert breaker.state == "open"

    other = CircuitBreaker(clock)
    other.record(False)
    other.record(False)
    clock.advance(timedelta(minutes=2))
    for ok in (True, True, False):
        other.record(ok)
    assert other.state == "closed"  # Old failures fell out of the window.


async def test_bucket_waits_then_refuses_beyond_the_allowed_wait() -> None:
    clock = FakeClock()
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock.advance(timedelta(seconds=seconds))

    bucket = TokenBucket(clock, per_minute=60, sleep=sleep)
    await bucket.take(0)
    bucket.observe(remaining=0, retry_after_s=None)
    await bucket.take(5)
    assert slept == [pytest.approx(1.0)]
    bucket.observe(remaining=None, retry_after_s=20)
    with pytest.raises(RateLimitWait):
        await bucket.take(10)
    await bucket.take(30)
    assert slept[-1] == pytest.approx(20.0)


def test_board_keeps_one_state_per_account_and_model() -> None:
    board = HealthBoard(FakeClock(datetime(2026, 5, 1, tzinfo=UTC)))
    assert board.breaker("a", "m") is board.breaker("a", "m")
    assert board.breaker("a", "m") is not board.breaker("a", "n")
    assert board.bucket("a", "m") is board.bucket("a", "m")
