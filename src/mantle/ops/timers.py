"""Enqueue UTC maintenance slots once even when several workers are running."""

from datetime import UTC, datetime

from mantle.core.protocol import Clock
from mantle.substrate.evaluations_protocol import scheduled_week, weekly_job
from mantle.substrate.jobs_protocol import JobDraft, JobQueue
from mantle.substrate.nightly_protocol import SCHEDULE

PURGE_AUTH = "auth.purge_expired"
MAINTAIN_EVENTS = "events.maintain_partitions"
PURGE_CONTEXT = "context.purge_traces"

_INTERVALS = {PURGE_AUTH: 5 * 60, MAINTAIN_EVENTS: 60 * 60}


class Timers:
    def __init__(
        self,
        queue: JobQueue,
        clock: Clock,
        *,
        context_enabled: bool = False,
        public_evaluations: bool = False,
    ) -> None:
        self._queue = queue
        self._clock = clock
        self._public = context_enabled and public_evaluations
        self._last_slots: dict[str, int] = {}
        self._intervals = _INTERVALS | (
            {PURGE_CONTEXT: 24 * 60 * 60, SCHEDULE: 60 * 60} if context_enabled else {}
        )

    async def tick(self) -> None:
        now = self._clock.now()
        if self._public:
            day = scheduled_week(now)
            if self._last_slots.get("public", 0) < day.toordinal():
                await self._queue.enqueue(weekly_job(day), now)
                self._last_slots["public"] = day.toordinal()
        for kind, period in self._intervals.items():
            slot = int(now.timestamp()) // period
            previous = self._last_slots.get(kind)
            if previous is not None and previous >= slot:
                continue
            start = datetime.fromtimestamp(slot * period, UTC)
            payload = {}
            if kind == SCHEDULE:
                payload["hour"] = start.isoformat().replace("+00:00", "Z")
                if previous is None or previous + 1 < slot:
                    payload["catch_up"] = "yes"
            draft = JobDraft("background", kind, start, f"timer:{kind}:{slot}", payload=payload)
            await self._queue.enqueue(draft, now)
            self._last_slots[kind] = slot
