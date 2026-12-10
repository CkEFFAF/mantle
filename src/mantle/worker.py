"""Composition root for the Mantle worker executable."""

import asyncio
import logging
import signal
import sys
from contextlib import suppress

from mantle.core.clock import SystemClock
from mantle.core.settings import Settings
from mantle.ops.jobs import Worker
from mantle.ops.timers import MAINTAIN_EVENTS, PURGE_AUTH, Timers
from mantle.ops.worker import run_worker, wait_for_work
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job

_LOGGER = logging.getLogger(__name__)


async def _run(config: Settings) -> None:
    dsn = config.database_url
    if dsn is None:
        raise SystemExit("MANTLE_DATABASE_URL is required by mantle-worker")
    stop = asyncio.Event()
    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    clock = SystemClock()
    delay = 1
    while not stop.is_set():
        try:
            database = await Database.open(
                dsn.get_secret_value(),
                min_size=config.database_pool_min_size,
                max_size=config.database_pool_max_size,
                command_timeout=config.database_command_timeout,
            )
        except CONNECTION_ERRORS:
            _LOGGER.warning("Job worker waiting for PostgreSQL")
            await wait_for_work(stop, delay)
            delay = min(30, delay * 2)
            continue
        try:
            queue = PostgresJobQueue(database, kinds=(PURGE_AUTH, MAINTAIN_EVENTS))
            auth = PostgresAuthStore(database)
            worker = Worker(queue, clock)

            @worker.job_handler(PURGE_AUTH)
            async def purge_auth(_job: Job) -> None:
                await auth.purge_expired(clock.now())

            @worker.job_handler(MAINTAIN_EVENTS)
            async def maintain_events(_job: Job) -> None:
                now = clock.now()
                await queue.maintain_event_partitions(now)
                await queue.purge_completed(now)

            try:
                await run_worker(worker, Timers(queue, clock), stop)
            except* CONNECTION_ERRORS:
                _LOGGER.warning("Job worker lost the PostgreSQL connection")
        finally:
            with suppress(*CONNECTION_ERRORS):
                await database.close()
        if not stop.is_set():
            await wait_for_work(stop, delay)
            delay = min(30, delay * 2)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(_run(Settings()))
    except KeyboardInterrupt:
        pass
