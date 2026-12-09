"""Keep the fake and PostgreSQL queue aligned across concurrent claims and retries."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.substrate.database import Database
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.jobs_protocol import JobDraft, JobHealth, JobQueue

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ALICE = UUID(int=415)
BOB = UUID(int=416)


@pytest.fixture
async def postgres(migrated_database: DatabaseUrls) -> AsyncIterator[JobQueue]:
    database = await Database.open(migrated_database.app, min_size=1, max_size=8)
    try:
        yield PostgresJobQueue(database)
    finally:
        await database.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
            connection.execute("TRUNCATE admin.jobs RESTART IDENTITY")


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def queue(request: pytest.FixtureRequest) -> JobQueue:
    if request.param == "postgres":
        return request.getfixturevalue("postgres")
    return InMemoryJobQueue()


async def test_concurrent_dedupe_survives_completion_and_expires(queue: JobQueue) -> None:
    draft = JobDraft("background", "timer.fixture", NOW, "timer:fixture:1")
    ids = await asyncio.gather(*(queue.enqueue(draft, NOW) for _ in range(8)))
    assert len(set(ids)) == 1
    assert await queue.health(NOW) == JobHealth(queued=1)
    (job,) = await queue.claim("background", 1, 20, NOW)
    assert await queue.complete(job, NOW)
    assert await queue.enqueue(draft, NOW) == job.id
    assert await queue.health(NOW) == JobHealth()
    await queue.purge_completed(NOW + timedelta(days=8))
    assert await queue.enqueue(draft, NOW + timedelta(days=8)) != job.id


async def test_claims_are_disjoint_prioritized_fair_and_lane_bound(queue: JobQueue) -> None:
    alice = await asyncio.gather(
        *(
            queue.enqueue(
                JobDraft("interactive", "fixture", NOW, f"alice-{index}", ALICE, priority=index),
                NOW,
            )
            for index in range(12)
        )
    )
    bob = await queue.enqueue(JobDraft("interactive", "fixture", NOW, "bob", BOB), NOW)
    later = NOW + timedelta(minutes=1)
    await queue.enqueue(JobDraft("interactive", "fixture", later, "future", BOB), NOW)
    background = await queue.enqueue(JobDraft("background", "fixture", NOW, "background"), NOW)
    first = await queue.claim("interactive", 2, 25, NOW)
    assert {job.id for job in first} == {alice[-1], bob}
    concurrent = await asyncio.gather(*(queue.claim("interactive", 3, 25, NOW) for _ in range(6)))
    remaining = [job.id for batch in concurrent for job in batch]
    assert len(remaining) == len(set(remaining)) == 11
    assert set(remaining) == set(alice[:-1])
    assert [job.id for job in await queue.claim("background", 1, 25, NOW)] == [background]
    assert await queue.health(NOW) == JobHealth(queued=1, running=14)


async def test_retry_and_old_lease_cannot_finalize_a_new_claim(queue: JobQueue) -> None:
    await queue.enqueue(
        JobDraft("background", "fixture", NOW, "retry-fixture", max_attempts=3), NOW
    )
    (old,) = await queue.claim("background", 1, 10, NOW)
    expiry = NOW + timedelta(seconds=10)
    assert not await queue.complete(old, expiry)
    (new,) = await queue.claim("background", 1, 20, expiry)
    assert new.id == old.id and new.attempts == 2 and new.last_error_code == "lease_expired"
    assert not await queue.complete(old, expiry)
    assert not await queue.fail(old, "stale", expiry, expiry)
    retry_at = expiry + timedelta(seconds=5)
    assert await queue.fail(new, "retryable", retry_at, expiry)
    assert await queue.claim("background", 1, 1, expiry) == []
    (final,) = await queue.claim("background", 1, 1, retry_at)
    assert final.attempts == 3 and final.last_error_code == "retryable"
    assert await queue.fail(final, "permanent", retry_at, retry_at)
    assert await queue.claim("background", 1, 1, retry_at + timedelta(days=1)) == []
    assert await queue.health(retry_at) == JobHealth(dead_letters=1)


async def test_last_attempt_lease_expiry_is_visible_as_a_dead_letter(queue: JobQueue) -> None:
    await queue.enqueue(JobDraft("background", "fixture", NOW, "lease", max_attempts=1), NOW)
    (job,) = await queue.claim("background", 1, 1, NOW)
    assert await queue.health(NOW) == JobHealth(running=1)
    expired = NOW + timedelta(seconds=1)
    assert await queue.health(expired) == JobHealth(dead_letters=1)
    assert await queue.claim("background", 1, 1, expired) == []
    assert not await queue.complete(job, expired)


@pytest.mark.integration
def test_event_partition_maintenance_is_idempotent_and_keeps_leaves_private(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.app)) as connection:
        now = SystemClock().now()
        try:
            for _ in range(2):
                connection.execute("SELECT admin.maintain_event_partitions(%s)", (now,))
            partitions = connection.execute("""
                SELECT c.relrowsecurity, c.relforcerowsecurity,
                    has_table_privilege('mantle_app', c.oid, 'SELECT')
                FROM pg_partition_tree('public.events') JOIN pg_class AS c ON c.oid = relid
                WHERE isleaf
            """).fetchall()
            assert partitions == [(True, True, False)] * 3
        finally:
            connection.rollback()
