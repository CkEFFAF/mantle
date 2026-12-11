"""Keep the fake and PostgreSQL queue aligned across concurrent claims and retries."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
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


@pytest.mark.integration
async def test_summary_can_keep_waiting_after_its_final_claim(postgres: JobQueue) -> None:
    from mantle.substrate.protocol import InvalidUnitOfWork

    assert isinstance(postgres, PostgresJobQueue)
    queue = PostgresJobQueue(postgres._database, kinds=("conversation.summarize",))
    ctx = TenantContext(ALICE)
    draft = JobDraft(
        "background",
        "conversation.summarize",
        NOW,
        "fixture:summary",
        ALICE,
        {"kind": "idle"},
        max_attempts=1,
    )
    await queue.enqueue_summary(ctx, draft, NOW)
    (first,) = await queue.claim("background", 1, 30, NOW)
    later = NOW + timedelta(minutes=1)
    with pytest.raises(InvalidUnitOfWork):
        await queue.defer_summary(TenantContext(BOB), first, NOW, later)
    assert await queue.defer_summary(ctx, first, NOW, later)
    assert not await queue.defer_summary(ctx, first, NOW, later)
    assert not await queue.claim("background", 1, 30, NOW)
    (next_job,) = await queue.claim("background", 1, 30, later)
    assert next_job.id != first.id and next_job.idempotency_key == first.idempotency_key
    assert next_job.attempts == next_job.max_attempts == 1
    assert await queue.complete(next_job, later)


async def test_claim_round_robins_only_the_first_thousand_due_jobs(queue: JobQueue) -> None:
    early = NOW - timedelta(minutes=1)
    for kind in ("conversation.route", "conversation.summarize"):
        await queue.enqueue(JobDraft("background", kind, early, kind, priority=1000), NOW)
    alice = await asyncio.gather(
        *(
            queue.enqueue(
                JobDraft("background", "fixture", early, f"early-{index}", ALICE, priority=index),
                NOW,
            )
            for index in range(999)
        )
    )
    bob = await queue.enqueue(JobDraft("background", "fixture", early, "peer", BOB), NOW)
    late = await queue.enqueue(
        JobDraft("background", "fixture", NOW, "outside-window", ALICE, priority=1000), NOW
    )

    first = await queue.claim("background", 2, 30, NOW)
    assert {job.id for job in first} == {alice[-1], bob}
    next_batch = await queue.claim("background", 1, 30, NOW)
    assert [job.id for job in next_batch] == [late]


@pytest.mark.integration
async def test_claim_locks_only_the_selected_job_during_a_concurrent_claim(
    postgres: JobQueue, migrated_database: DatabaseUrls
) -> None:
    first = await postgres.enqueue(JobDraft("interactive", "fixture", NOW, "locked-first"), NOW)
    second = await postgres.enqueue(JobDraft("interactive", "fixture", NOW, "locked-second"), NOW)

    with psycopg.connect(psycopg_url(migrated_database.app)) as connection:
        selected = connection.execute(
            "SELECT id FROM admin.claim_jobs('interactive', 1, 30, %s)", (NOW,)
        ).fetchall()
        assert selected == [(first,)]
        concurrent = await postgres.claim("interactive", 1, 30, NOW)
        assert [job.id for job in concurrent] == [second]


async def test_last_attempt_lease_expiry_is_visible_as_a_dead_letter(queue: JobQueue) -> None:
    await queue.enqueue(JobDraft("background", "fixture", NOW, "lease", max_attempts=1), NOW)
    (job,) = await queue.claim("background", 1, 1, NOW)
    assert await queue.health(NOW) == JobHealth(running=1)
    expired = NOW + timedelta(seconds=1)
    assert await queue.health(expired) == JobHealth(dead_letters=1)
    assert await queue.claim("background", 1, 1, expired) == []
    assert not await queue.complete(job, expired)


@pytest.mark.integration
async def test_route_jobs_are_reserved_and_claimed_in_conversation_order(
    postgres: JobQueue, migrated_database: DatabaseUrls
) -> None:
    first = await postgres.enqueue(
        JobDraft(
            "interactive",
            "conversation.route",
            NOW,
            "first",
            ALICE,
            payload={"conversation_id": "chat-1"},
        ),
        NOW,
    )
    later = await postgres.enqueue(
        JobDraft(
            "interactive",
            "conversation.route",
            NOW,
            "later",
            ALICE,
            payload={"conversation_id": "chat-1"},
            priority=10,
        ),
        NOW,
    )
    earlier_due = NOW - timedelta(seconds=1)
    await asyncio.gather(
        *(
            postgres.enqueue(
                JobDraft(
                    "interactive",
                    "conversation.route",
                    earlier_due,
                    f"blocked-route-{index}",
                    ALICE,
                    payload={"conversation_id": "chat-1"},
                ),
                NOW,
            )
            for index in range(1000)
        )
    )
    separate = await postgres.enqueue(
        JobDraft(
            "interactive",
            "conversation.route",
            NOW,
            "separate",
            ALICE,
            payload={"conversation_id": "chat-2"},
        ),
        NOW,
    )
    generic = await postgres.enqueue(JobDraft("interactive", "fixture", NOW, "general"), NOW)
    summary = await postgres.enqueue(
        JobDraft("background", "conversation.summarize", NOW, "summary-fixture", ALICE), NOW
    )
    assert [job.id for job in await postgres.claim("interactive", 10, 30, NOW)] == [generic]
    unfiltered = await postgres.claim("background", 10, 30, NOW)
    assert unfiltered == []

    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        summaries = PostgresJobQueue(database, kinds=("conversation.summarize",))
        assert [job.id for job in await summaries.claim("background", 10, 30, NOW)] == [summary]
        routes = PostgresJobQueue(database, kinds=("conversation.route",))
        claimed = await routes.claim("interactive", 10, 30, NOW)
        assert {job.id for job in claimed} == {first, separate}
        first_job = next(job for job in claimed if job.id == first)
        retry_at = NOW + timedelta(seconds=1)
        failed = await routes.fail(first_job, "handler_failed", retry_at, NOW)
        assert failed
        blocked = await routes.claim("interactive", 10, 30, NOW)
        assert blocked == []
        (retry,) = await routes.claim("interactive", 10, 30, retry_at)
        assert retry.id == first and retry.attempts == 2
        completed = await routes.complete(retry, retry_at)
        assert completed
        assert [job.id for job in await routes.claim("interactive", 10, 30, retry_at)] == [later]
    finally:
        await database.close()


@pytest.mark.integration
async def test_an_uncovered_summary_can_restart_with_a_new_lease_identity(
    postgres: JobQueue, migrated_database: DatabaseUrls
) -> None:
    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        queue = PostgresJobQueue(database, kinds=("conversation.summarize",))
        owner = TenantContext(ALICE)
        draft = JobDraft(
            "background",
            "conversation.summarize",
            NOW,
            "requeue-summary",
            ALICE,
            payload={"kind": "manual"},
            max_attempts=1,
        )
        first_id = await queue.enqueue_summary(owner, draft, NOW)
        (old,) = await queue.claim("background", 1, 10, NOW)
        assert old.id == first_id
        same_id = await queue.enqueue_summary(owner, draft, NOW)
        assert same_id == first_id
        expired_at = NOW + timedelta(seconds=10)
        async with database.tenant_transaction(TenantContext(BOB)) as connection:
            await connection.execute(
                "SELECT admin.clear_finished_summary_job($1, $2, $3)",
                draft.idempotency_key,
                expired_at,
                True,
            )
        assert (await queue.health(expired_at)).dead_letters == 1
        new_id = await queue.enqueue_summary(owner, draft, expired_at)
        assert new_id != first_id
        (replacement,) = await queue.claim("background", 1, 10, expired_at)
        stale = await queue.complete(old, expired_at)
        assert not stale and replacement.id == new_id
        completed = await queue.complete(replacement, expired_at)
        assert completed
        resumed = await queue.enqueue_summary(owner, draft, expired_at)
        assert resumed != new_id
    finally:
        await database.close()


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
