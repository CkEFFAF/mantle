from datetime import timedelta

from mantle.core.fakes import FakeClock
from mantle.ops.jobs import Worker
from mantle.ops.timers import MAINTAIN_EVENTS, PURGE_AUTH, Timers
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.jobs_protocol import Job, JobDraft, JobHealth


async def test_two_workers_share_each_utc_maintenance_slot() -> None:
    queue = InMemoryJobQueue()
    clock = FakeClock()
    one, two = Timers(queue, clock), Timers(queue, clock)
    await one.tick()
    await two.tick()
    first = await queue.claim("background", 10, 30, clock.now())
    assert {job.kind for job in first} == {PURGE_AUTH, MAINTAIN_EVENTS}
    for job in first:
        assert await queue.complete(job, clock.now())
    clock.advance(timedelta(minutes=4, seconds=59))
    await one.tick()
    assert await queue.health(clock.now()) == JobHealth()
    clock.advance(timedelta(seconds=1))
    await one.tick()
    await two.tick()
    (next_slot,) = await queue.claim("background", 10, 30, clock.now())
    assert next_slot.kind == PURGE_AUTH
    assert next_slot.run_after == clock.now()


async def test_worker_retries_with_backoff_and_handles_both_lanes() -> None:
    queue = InMemoryJobQueue()
    clock = FakeClock()
    worker = Worker(queue, clock, jitter=lambda _bound: 0)
    handled: list[str] = []

    @worker.job_handler("fixture")
    async def handler(job: Job) -> None:
        handled.append(job.lane)
        if job.lane == "background":
            raise ValueError("Synthetic handler failure")

    await queue.enqueue(JobDraft("interactive", "fixture", clock.now(), "interactive"), clock.now())
    await queue.enqueue(
        JobDraft("background", "fixture", clock.now(), "background", max_attempts=3), clock.now()
    )
    assert await worker.run_once() == 2
    assert set(handled) == {"interactive", "background"}
    clock.advance(timedelta(seconds=4))
    assert await worker.run_once() == 0
    clock.advance(timedelta(seconds=1))
    assert await worker.run_once() == 1
    clock.advance(timedelta(seconds=9))
    assert await worker.run_once() == 0
    clock.advance(timedelta(seconds=1))
    assert await worker.run_once() == 1
    assert handled.count("background") == 3
    assert await queue.health(clock.now()) == JobHealth(dead_letters=1)
