"""Enqueue UTC maintenance slots once even when several workers are running."""

from datetime import UTC, datetime

from mantle.core.protocol import Clock
from mantle.substrate.jobs_protocol import JobDraft, JobQueue

PURGE_AUTH = "auth.purge_expired"
MAINTAIN_EVENTS = "events.maintain_partitions"
PURGE_CONTEXT = "context.purge_traces"

_INTERVALS = {PURGE_AUTH: 5 * 60, MAINTAIN_EVENTS: 60 * 60}


class Timers:
    def __init__(self, queue: JobQueue, clock: Clock, *, context_enabled: bool = False) -> None:
        self._queue = queue
        self._clock = clock
        self._last_slots: dict[str, int] = {}
        self._intervals = _INTERVALS | ({PURGE_CONTEXT: 24 * 60 * 60} if context_enabled else {})

    async def tick(self) -> None:
        now = self._clock.now()
        for kind, period in self._intervals.items():
            slot = int(now.timestamp()) // period
            previous = self._last_slots.get(kind)
            if previous is not None and previous >= slot:
                continue
            start = datetime.fromtimestamp(slot * period, UTC)
            draft = JobDraft("background", kind, start, f"timer:{kind}:{slot}")
            await self._queue.enqueue(draft, now)
            self._last_slots[kind] = slot
