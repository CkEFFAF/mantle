import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Lock
from uuid import UUID

from .clock import SystemClock
from .protocol import Clock

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_RANDOM_LOW_MASK = (1 << 62) - 1


class UUID7Source:
    """Make UUIDv7s in ascending order for the lifetime of this generator."""

    def __init__(
        self, clock: Clock | None = None, randbits: Callable[[int], int] = secrets.randbits
    ) -> None:
        self._clock = clock if clock is not None else SystemClock()
        self._randbits = randbits
        self._lock = Lock()
        self._last_ms = -1
        self._random = 0

    def __call__(self) -> UUID:
        with self._lock:
            elapsed = self._clock.now() - _EPOCH
            milliseconds = (elapsed.days * 86400 + elapsed.seconds) * 1000
            milliseconds += elapsed.microseconds // 1000
            if not 0 <= milliseconds < 1 << 48:
                raise ValueError("Clock is outside the UUIDv7 timestamp range")
            if milliseconds > self._last_ms:
                self._last_ms = milliseconds
                self._random = self._randbits(74)
            elif self._random == (1 << 74) - 1:
                self._last_ms += 1
                if self._last_ms >= 1 << 48:
                    raise OverflowError("UUIDv7 timestamp exhausted")
                self._random = self._randbits(74)
            else:
                self._random += 1

            high = self._random >> 62
            low = self._random & _RANDOM_LOW_MASK
            return UUID(int=(self._last_ms << 80) | (7 << 76) | (high << 64) | (2 << 62) | low)
