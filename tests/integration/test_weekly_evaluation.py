"""Only an active public benchmark lease can publish immutable global aggregates."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.evals import longmem
from mantle.substrate.database import Database
from mantle.substrate.evaluations import PostgresEvaluationStore, PostgresWeeklyStore
from mantle.substrate.evaluations_fakes import InMemoryWeeklyStore
from mantle.substrate.evaluations_protocol import (
    EVAL_RUN,
    WeeklyScore,
    WeeklyStore,
    scheduled_week,
    weekly_job,
)
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.jobs_protocol import JobQueue
from mantle.worker import evaluation_worker

ALICE = TenantContext(UUID(int=201))
RUN = UUID(int=58001)


@dataclass
class Stores:
    queue: JobQueue
    weekly: WeeklyStore
    db: Database | None = None


@pytest.fixture
async def weekly_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM admin.jobs WHERE owner_id IS NULL AND kind='eval.run' AND idempotency_key LIKE 'eval:public:%'"
            )
            conn.execute(
                "DELETE FROM public.eval_runs WHERE owner_kind='global' AND suite='longmemeval'"
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    if request.param == "fake":
        queue = InMemoryJobQueue()
        return Stores(queue, InMemoryWeeklyStore(queue))
    db = request.getfixturevalue("weekly_db")
    return Stores(PostgresJobQueue(db, kinds=(EVAL_RUN,)), PostgresWeeklyStore(db), db)


async def test_lease_and_duplicate_publication(stores: Stores) -> None:
    queue = stores.queue
    now = SystemClock().now()
    week = scheduled_week(now)
    task = weekly_job(week)
    await queue.enqueue(task, now)
    (stale,) = await queue.claim("background", 1, 30, now)
    later = now + timedelta(seconds=31)
    (live,) = await queue.claim("background", 1, 30, later)
    score = WeeklyScore(RUN, week, later, later, 670000, 680000, 100, 57)
    for job in (
        stale,
        replace(live, owner_id=ALICE.user_id),
        replace(live, payload={"week": "bad"}),
    ):
        recorded = await stores.weekly.record(job, score)
        assert not recorded
    for wrong in (
        replace(score, hits=121),
        replace(score, recall_ppm=980000),
        replace(score, ended_at=now),
        replace(score, week=week - timedelta(days=7)),
        replace(score, complete=112),
    ):
        recorded = await stores.weekly.record(live, wrong)
        assert not recorded
    if stores.db:
        async with stores.db.unscoped_transaction() as conn:
            # Exercise the definer itself without the application prechecks.
            for recall, attempted_week in [(980000, week), (670000, week - timedelta(days=7))]:
                allowed = await conn.fetchval(
                    "SELECT admin.record_longmemeval($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                    live.id,
                    live.attempts,
                    score.id,
                    attempted_week,
                    later,
                    later,
                    recall,
                    680000,
                    100,
                    57,
                )
                assert allowed is False
    results = await asyncio.gather(*(stores.weekly.record(live, score) for _ in range(2)))
    assert all(results)
    repeated = await stores.weekly.record(
        live, replace(score, recall_ppm=650000, id=UUID(int=58002))
    )
    assert repeated
    finished = await queue.complete(live, later)
    assert finished
    after = await stores.weekly.record(live, score)
    assert not after
    if stores.db is None:
        assert isinstance(stores.weekly, InMemoryWeeklyStore)
        assert stores.weekly.results == {week: score}
        return
    db = stores.db
    async with db.tenant_transaction(ALICE) as conn:
        rows = await conn.fetch(
            "SELECT id,config,metrics FROM public.eval_runs WHERE owner_kind='global' AND suite='longmemeval'"
        )
        assert len(rows) == 1 and rows[0]["id"] == RUN
        assert rows[0]["config"] == {
            "week": week.isoformat(),
            "protocol": longmem.PROTOCOL,
            "previous_ppm": 680000,
        }
        assert rows[0]["metrics"] == {
            "questions": 120,
            "hit_at_5": 100,
            "all_at_5": 57,
            "recall_ppm": 670000,
            "passed": True,
        }
        denied = await conn.execute("UPDATE public.eval_runs SET metrics='{}' WHERE id=$1", RUN)
        assert denied == "UPDATE 0"
    assert not await PostgresEvaluationStore(db).runs(ALICE)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with db.tenant_transaction(ALICE) as conn:
            await conn.execute(
                """INSERT INTO public.eval_runs(owner_kind,owner_id,id,suite,metrics,config,started_at)
                VALUES('global',$1,$2,'longmemeval','{}','{}',$3)""",
                UUID(int=0),
                UUID(int=901),
                later,
            )


@pytest.mark.integration
async def test_worker_records_regression_without_storing_content(
    weekly_db: Database, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    db = weekly_db
    now = SystemClock().now()
    clock = FakeClock(now)
    queue = PostgresJobQueue(db, kinds=(EVAL_RUN,))
    await queue.enqueue(weekly_job(scheduled_week(now)), now)
    monkeypatch.setattr(
        longmem, "evaluate", lambda path, rank: longmem.PublicScore(120, 500000, 77, 45)
    )
    worker = evaluation_worker(db, Settings(longmemeval_path=tmp_path / "private-name"), clock)
    handled = await worker.run_once()
    assert handled == 1
    async with db.tenant_transaction(ALICE) as conn:
        row = await conn.fetchrow(
            "SELECT config,metrics FROM public.eval_runs WHERE owner_kind='global' AND suite='longmemeval'"
        )
        assert row and row["metrics"]["passed"] is False and "private-name" not in str(row)
