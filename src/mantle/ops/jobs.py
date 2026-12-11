"""Run registered job handlers with bounded leases and retry delays."""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import timedelta

from mantle.core.protocol import Clock
from mantle.substrate.jobs_protocol import Job, JobQueue

type JobHandler = Callable[[Job], Awaitable[None]]
_LEASE_SECONDS = 30
_EXECUTION_SECONDS = 20
_LOGGER = logging.getLogger(__name__)


class JobRescheduled(Exception):
    """The handler replaced this job through a lease-fenced transaction."""


class JobHandled(Exception):
    """The handler attempted to finish the job within its data transaction."""


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        clock: Clock,
        *,
        jitter: Callable[[int], int] = secrets.randbelow,
        execution_seconds: int = _EXECUTION_SECONDS,
    ) -> None:
        self._queue = queue
        self._clock = clock
        self._jitter = jitter
        self._execution_seconds = execution_seconds
        self._lease_seconds = max(_LEASE_SECONDS, execution_seconds + 10)
        self._handlers: dict[str, JobHandler] = {}

    def job_handler(self, kind: str) -> Callable[[JobHandler], JobHandler]:
        def register(handler: JobHandler) -> JobHandler:
            if kind in self._handlers:
                raise ValueError("Job handler is already registered")
            self._handlers[kind] = handler
            return handler

        return register

    async def run_once(self) -> int:
        interactive = await self._queue.claim(
            "interactive", 4, self._lease_seconds, self._clock.now()
        )
        background = await self._queue.claim(
            "background", 2, self._lease_seconds, self._clock.now()
        )
        async with asyncio.TaskGroup() as batch:
            for job in [*interactive, *background]:
                batch.create_task(self._execute(job))
        return len(interactive) + len(background)

    async def _execute(self, job: Job) -> None:
        handler = self._handlers.get(job.kind)
        code: str | None = "unknown_job" if handler is None else None
        if handler is not None:
            try:
                async with asyncio.timeout(self._execution_seconds):
                    await handler(job)
            except (JobRescheduled, JobHandled):
                return
            except TimeoutError:
                code = "handler_timeout"
            except Exception:
                code = "handler_failed"
        now = self._clock.now()
        if code is None:
            if not await self._queue.complete(job, now):
                _LOGGER.warning("Job %s completed after its lease", job.id)
            return
        delay = min(3600, 5 * 2 ** (job.attempts - 1))
        with_jitter = min(3600, delay + self._jitter(delay // 4 + 1))
        retry = now + timedelta(seconds=with_jitter)
        await self._queue.fail(job, code, retry, now)
        _LOGGER.warning("Job %s failed with %s", job.id, code)
