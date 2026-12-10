"""Per-process circuit breakers and token buckets for (account, model) pairs (m27 §4.3).

Each gateway process keeps its own state; nothing is shared between processes.
"""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from mantle.core.protocol import Clock

type BreakerState = Literal["closed", "open", "half_open"]
OPEN_FOR = timedelta(seconds=30)
RATE_WINDOW = timedelta(minutes=1)
CONSECUTIVE_FAILURES = 5
MIN_SAMPLES = 4


@dataclass(slots=True)
class CircuitBreaker:
    """Opens after five failures in a row or more than half failing in a minute."""

    clock: Clock
    _results: deque[tuple[datetime, bool]] = field(default_factory=deque)
    _consecutive: int = 0
    _opened_at: datetime | None = None
    _probing: bool = False

    @property
    def state(self) -> BreakerState:
        if self._opened_at is None:
            return "closed"
        if self.clock.now() - self._opened_at >= OPEN_FOR:
            return "half_open"
        return "open"

    def allow(self) -> bool:
        """Whether a call may go ahead; half-open lets exactly one probe through."""
        current = self.state
        if current == "closed":
            return True
        if current == "half_open" and not self._probing:
            self._probing = True
            return True
        return False

    def record(self, ok: bool) -> None:
        now = self.clock.now()
        if self._opened_at is not None:
            self._probing = False
            if ok:
                self._opened_at = None
                self._results.clear()
                self._consecutive = 0
            else:
                self._opened_at = now
            return
        self._results.append((now, ok))
        while self._results and now - self._results[0][0] > RATE_WINDOW:
            self._results.popleft()
        self._consecutive = 0 if ok else self._consecutive + 1
        failures = sum(1 for _, good in self._results if not good)
        if self._consecutive >= CONSECUTIVE_FAILURES or (
            len(self._results) >= MIN_SAMPLES and failures * 2 > len(self._results)
        ):
            self._opened_at = now


class RateLimitWait(Exception):
    """The bucket stayed empty for longer than the caller may wait."""


@dataclass(slots=True)
class TokenBucket:
    """Requests per minute; providers' rate-limit headers adjust what is left."""

    clock: Clock
    per_minute: int = 600
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    _available: float = -1.0
    _updated: datetime | None = None
    _blocked_until: datetime | None = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def _refill(self) -> None:
        now = self.clock.now()
        if self._updated is None or self._available < 0:
            self._available = float(self.per_minute)
        else:
            elapsed = (now - self._updated).total_seconds()
            self._available = min(
                float(self.per_minute), self._available + elapsed * self.per_minute / 60
            )
        self._updated = now

    def observe(self, remaining: int | None, retry_after_s: float | None) -> None:
        """Trust the provider: what it says is left caps what we think is left."""
        self._refill()
        if remaining is not None:
            self._available = min(self._available, float(remaining))
        if retry_after_s is not None:
            self._blocked_until = self.clock.now() + timedelta(seconds=retry_after_s)
            self._available = 0.0

    def wait_time(self) -> float:
        self._refill()
        now = self.clock.now()
        blocked = (
            (self._blocked_until - now).total_seconds()
            if self._blocked_until is not None and self._blocked_until > now
            else 0.0
        )
        missing = max(0.0, 1.0 - self._available) * 60 / self.per_minute
        return max(blocked, missing)

    async def take(self, max_wait_s: float) -> None:
        async with self._lock:
            delay = self.wait_time()
            if delay > max_wait_s:
                raise RateLimitWait
            if delay > 0:
                await self.sleep(delay)
                self._refill()
            self._available = max(0.0, self._available - 1.0)


@dataclass(slots=True)
class HealthBoard:
    clock: Clock
    per_minute: int = 600
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    _breakers: dict[tuple[str, str], CircuitBreaker] = field(default_factory=dict)
    _buckets: dict[tuple[str, str], TokenBucket] = field(default_factory=dict)

    def breaker(self, account: str, model: str) -> CircuitBreaker:
        key = (account, model)
        if key not in self._breakers:
            self._breakers[key] = CircuitBreaker(self.clock)
        return self._breakers[key]

    def bucket(self, account: str, model: str) -> TokenBucket:
        key = (account, model)
        if key not in self._buckets:
            self._buckets[key] = TokenBucket(self.clock, self.per_minute, self.sleep)
        return self._buckets[key]
