from datetime import UTC, datetime, timedelta


class FakeClock:
    def __init__(self, start: datetime = datetime(2026, 1, 1, tzinfo=UTC)) -> None:
        if start.utcoffset() is None:
            raise ValueError("A clock needs a timezone-aware start time")
        self._time = start.astimezone(UTC)

    def now(self) -> datetime:
        return self._time

    def advance(self, interval: timedelta) -> None:
        self._time += interval
