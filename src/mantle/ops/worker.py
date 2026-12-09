"""Drive the queue until the process receives a shutdown signal."""

import asyncio
from contextlib import suppress

from .jobs import Worker
from .timers import Timers


async def wait_for_work(stop: asyncio.Event, seconds: float) -> None:
    with suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)


async def run_worker(worker: Worker, timers: Timers, stop: asyncio.Event) -> None:
    while not stop.is_set():
        await timers.tick()
        if await worker.run_once() == 0:
            await wait_for_work(stop, 1)
