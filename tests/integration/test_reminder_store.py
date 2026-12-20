"""Shared PostgreSQL/fake contracts for private, budgeted project wakeups."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import timedelta
from unittest.mock import AsyncMock

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from research_fixtures import NOW, uid
from test_research_candidates_store import BOT, EXPIRES, NESTED, PROJECT, RUN
from test_research_candidates_store import candidate_db as candidate_db
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import (
    DIAGNOSE,
    DutyBudgetExceeded,
    DutyConflict,
    DutyNotFound,
    DutyStore,
    DutyTask,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_fakes import InMemoryReminderStore
from mantle.substrate.reminders_protocol import REMIND, Reminder, ReminderStore, reminder_task
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import Event
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

DUE = NOW + timedelta(hours=2)
REF, OTHER, ID, TASK, LEASE = (uid(i) for i in range(810, 815))
DRAFT = Reminder(ID, PROJECT, BOT, RUN, DUE, "Check the held-out result", (REF,), NOW)
EVENT = Event(uid(815), PROJECT, "exp.run.custom", "sdk")
THEIRS = f"user:{BOB.user_id}/project:vision"


@dataclass
class World:
    reminders: ReminderStore
    duties: DutyStore
    db: Database | None = None


@pytest.fixture
async def reminder_db(
    candidate_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        async with candidate_db.tenant_transaction(ALICE) as conn:
            await conn.execute("UPDATE public.bots SET tools=ARRAY['bot.remind'] WHERE id=$1", BOT)
        archive = PostgresResearchStore(candidate_db)
        for i, (project, ref) in enumerate(((PROJECT, REF), (NESTED, OTHER))):
            idea, variant = uid(820 + i), uid(825 + i)
            await archive.save_idea(ALICE, Idea(idea, project, "tail", "Tail"), NOW)
            await archive.save_variant(ALICE, Variant(variant, idea, "v1", "Baseline"), NOW)
            await PostgresExperimentStore(candidate_db).create(
                ALICE, ExperimentDraft(ref, "vision", "run", {}, ()), NOW
            )
            await PostgresRunInfoStore(candidate_db).save(ALICE, RunInfo(ref, variant), NOW)
        await PostgresEventStore(candidate_db).add(ALICE, EVENT, NOW)
        yield candidate_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id=%s AND kind IN ('duty.run','bot.reminder.wake')",
                "DELETE FROM public.research_events WHERE owner_id=%s",
                "DELETE FROM public.experiments WHERE owner_id=%s",
                "DELETE FROM public.research_ideas WHERE owner_id=%s",
            ):
                conn.execute(statement, (ALICE.user_id,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def world(request: pytest.FixtureRequest) -> World:
    if request.param == "postgres":
        db = request.getfixturevalue("reminder_db")
        return World(PostgresReminderStore(db), PostgresDutyStore(db), db)
    duties = InMemoryDutyStore({ALICE.user_id: {BOT}})
    duties.events[ALICE.user_id, EVENT.id] = EVENT
    store = InMemoryReminderStore(duties)
    store.activate(ALICE, PROJECT, BOT, RUN, 0, 1, EXPIRES)
    store.refs[ALICE.user_id, REF] = PROJECT
    store.refs[ALICE.user_id, OTHER] = NESTED
    return World(store, duties)


async def propose(store: ReminderStore, draft: Reminder = DRAFT) -> Reminder:
    return await store.propose(ALICE, draft, lease_epoch=0, bot_version=1)


async def schedule(store: ReminderStore, draft: Reminder = DRAFT) -> Reminder:
    row = await propose(store, draft)
    return await store.decide(ALICE, row.scope_id, row.id, "confirm", 1, NOW)


async def test_owner_lease_project_and_reference_fencing(world: World) -> None:
    store = world.reminders
    for draft in (
        replace(DRAFT, scope_id=NESTED),
        replace(DRAFT, bot_id=uid(899)),
        replace(DRAFT, run_id=uid(899)),
        replace(DRAFT, context_refs=(REF, OTHER)),
        replace(DRAFT, context_refs=(uid(899),)),
        replace(DRAFT, created_at=EXPIRES),
    ):
        with pytest.raises(DutyNotFound):
            await propose(store, draft)
    for epoch, version in ((0, 2), (2, 1)):
        with pytest.raises(DutyNotFound):
            await store.propose(ALICE, DRAFT, lease_epoch=epoch, bot_version=version)
    assert not await store.reminders(ALICE, PROJECT, BOT)
    assert await schedule(store) == replace(DRAFT, status="scheduled", version=2)
    with pytest.raises(DutyNotFound):
        await store.propose(BOB, replace(DRAFT, scope_id=THEIRS), lease_epoch=0, bot_version=1)
    for scope in (THEIRS, PROJECT):
        with pytest.raises(DutyNotFound):
            await store.reminders(BOB, scope, BOT)
        with pytest.raises(DutyNotFound):
            await store.decide(BOB, scope, ID, "cancel", 2, NOW)
    with pytest.raises(DutyNotFound):
        await store.decide(ALICE, NESTED, ID, "cancel", 2, NOW)
    with pytest.raises(DutyNotFound):
        await store.wake(BOB, ID, TASK, DUE)
    assert (await store.reminders(ALICE, PROJECT, BOT))[0].status == "scheduled"


async def test_invalid_candidates_and_direct_duty_creation_are_rejected(world: World) -> None:
    for draft in (
        replace(DRAFT, context_refs=(REF, REF)),
        replace(DRAFT, context_refs=tuple(uid(i) for i in range(9))),
        replace(DRAFT, due_at=NOW),
        replace(DRAFT, due_at=NOW + timedelta(days=31)),
        replace(DRAFT, note=" "),
        replace(DRAFT, note="x" * 601),
        replace(DRAFT, note="🧪" * 451),
        replace(DRAFT, status="scheduled"),
        replace(DRAFT, task_id=TASK),
        replace(DRAFT, after=3),
        replace(DRAFT, advice="forged"),
    ):
        with pytest.raises(DutyConflict):
            await propose(world.reminders, draft)
    with pytest.raises(DutyConflict):
        await world.duties.assign(ALICE, REMIND, BOT, NOW)
    with pytest.raises(DutyConflict):
        await world.duties.create(ALICE, reminder_task(DRAFT, TASK, "private", DUE))
    assert not await world.reminders.reminders(ALICE, PROJECT, BOT)


async def test_replayed_relative_deadline_cas_and_cancellation(world: World) -> None:
    store = world.reminders
    first = replace(DRAFT, after=7200)
    assert await propose(store, first) == DRAFT
    tick = timedelta(seconds=1)
    replay = replace(first, id=uid(877), created_at=NOW + tick, due_at=DUE + tick)
    assert await propose(store, replay) == DRAFT
    with pytest.raises(DutyConflict):
        await store.decide(ALICE, PROJECT, ID, "confirm", 1, DUE)
    decisions = await asyncio.gather(
        *(store.decide(ALICE, PROJECT, ID, "confirm", 1, NOW) for _ in range(2)),
        return_exceptions=True,
    )
    assert sum(isinstance(x, DutyConflict) for x in decisions) == 1
    with pytest.raises(DutyConflict):
        await store.decide(ALICE, PROJECT, ID, "cancel", 1, NOW)
    cancelled = await store.decide(ALICE, PROJECT, ID, "cancel", 2, NOW)
    assert (cancelled.status, cancelled.version) == ("cancelled", 3)
    assert await propose(store, replay) == cancelled
    await store.wake(ALICE, ID, TASK, DUE)
    with pytest.raises(DutyNotFound):
        await world.duties.get(ALICE, TASK)
    pending = await propose(store, replace(DRAFT, id=uid(878), note="pending"))
    disposed = await store.decide(ALICE, PROJECT, pending.id, "cancel", 1, NOW)
    assert (disposed.status, disposed.version) == ("cancelled", 2)


async def test_single_dispatch_bound_task_and_private_advice(world: World) -> None:
    store = world.reminders
    await propose(store)
    await store.wake(ALICE, ID, TASK, DUE)
    row = await store.decide(ALICE, PROJECT, ID, "confirm", 1, NOW)
    await store.wake(ALICE, ID, TASK, NOW)
    assert await store.reminders(ALICE, PROJECT, BOT) == [row]
    ids = (TASK, uid(879))
    await asyncio.gather(*(store.wake(ALICE, ID, key, DUE) for key in ids))
    [sent] = await store.reminders(ALICE, PROJECT, BOT)
    assert (sent.status, sent.version, sent.task_status) == ("dispatched", 3, "queued")
    assert sent.task_id is not None and sent.task_id in ids
    for key in ids:
        if key != sent.task_id:
            with pytest.raises(DutyNotFound):
                await world.duties.get(ALICE, key)
    task = await world.duties.get(ALICE, sent.task_id)
    assert task == reminder_task(row, sent.task_id, f"user:{ALICE.user_id}/agent:researcher", DUE)
    with pytest.raises(DutyConflict):
        await store.decide(ALICE, PROJECT, ID, "cancel", 3, DUE)
    await world.duties.claim(ALICE, task.id, LEASE, DUE)
    await world.duties.finish(ALICE, task.id, LEASE, "done", {"advice": "check the plot"}, DUE)
    assert await store.reminders(ALICE, PROJECT, BOT) == [
        replace(sent, task_status="done", advice="check the plot")
    ]
    assert not await world.duties.diagnoses(ALICE, PROJECT)


@pytest.mark.parametrize("revoke", ["tool", "reference"])
async def test_wake_rechecks_grants_and_run_links(world: World, revoke: str) -> None:
    store = world.reminders
    await schedule(store)
    if isinstance(store, InMemoryReminderStore):
        if revoke == "tool":
            store.granted.clear()
        else:
            store.refs.clear()
    else:
        assert world.db
        async with world.db.tenant_transaction(ALICE) as conn:
            if revoke == "tool":
                await conn.execute("UPDATE public.bots SET tools='{}' WHERE id=$1", BOT)
            else:
                await conn.execute(
                    "UPDATE public.research_runs SET variant_id=NULL WHERE experiment_id=$1", REF
                )
    await store.wake(ALICE, ID, TASK, DUE)
    assert (await store.reminders(ALICE, PROJECT, BOT))[0].status == "failed"
    with pytest.raises(DutyNotFound):
        await world.duties.get(ALICE, TASK)


async def test_reminders_and_diagnoses_compete_for_last_project_slot(world: World) -> None:
    store = world.reminders
    await world.duties.assign(ALICE, DIAGNOSE, BOT, NOW)
    for i in range(10):
        row = await schedule(store, replace(DRAFT, id=uid(900 + i), note=f"check result {i}"))
        if i < 9:
            await store.wake(ALICE, row.id, uid(920 + i), DUE)
    diagnostic = DutyTask(
        uid(940),
        BOT,
        DIAGNOSE,
        {"project": PROJECT, "event_id": str(EVENT.id), "run_id": None, "fingerprint": None},
        {"reserved_tokens": 5000},
        DUE,
    )
    wake, diagnosis = await asyncio.gather(
        store.wake(ALICE, uid(909), uid(929), DUE),
        world.duties.create(ALICE, diagnostic),
        return_exceptions=True,
    )
    assert wake is None
    rows = await store.reminders(ALICE, PROJECT, BOT)
    if isinstance(diagnosis, DutyBudgetExceeded):
        assert all(r.status == "dispatched" for r in rows)
    else:
        assert diagnosis == diagnostic
        assert sum(r.status == "budget_exceeded" for r in rows) == 1
    assert (
        sum(r.status == "dispatched" for r in rows)
        + len(await world.duties.diagnoses(ALICE, PROJECT))
        == 10
    )
    # A later reminder at exactly the rolling window boundary sees a fresh allowance.
    later = await schedule(store, replace(DRAFT, id=uid(950), due_at=DUE + timedelta(days=1)))
    await store.wake(ALICE, later.id, uid(951), later.due_at)
    assert (await world.duties.get(ALICE, uid(951))).bot_id == BOT


async def test_project_admission_bound_replay_and_expired_proposals(world: World) -> None:
    store = world.reminders

    def draft(i: int) -> Reminder:
        return replace(DRAFT, id=uid(1100 + i), note=f"proposal {i}", context_refs=())

    expiring = replace(draft(0), due_at=NOW + timedelta(seconds=1))
    await propose(store, expiring)
    for i in range(1, 99):
        await propose(store, draft(i))
    results = await asyncio.gather(
        propose(store, draft(99)),
        propose(store, draft(100)),
        return_exceptions=True,
    )
    assert sum(isinstance(x, DutyConflict) for x in results) == 1
    assert await propose(store, draft(1)) == draft(1)
    with pytest.raises(DutyConflict):
        await propose(store, draft(101))
    await propose(store, replace(draft(101), created_at=expiring.due_at))
    rows = await store.reminders(ALICE, PROJECT, BOT)
    assert len(rows) == 100 and expiring not in rows
    await store.decide(ALICE, PROJECT, draft(1).id, "cancel", 1, NOW)
    await schedule(store, replace(draft(102), created_at=expiring.due_at))
    rows = await store.reminders(ALICE, PROJECT, BOT)
    assert len(rows) == 100 and rows[0].status == "scheduled"
    assert all(row.status != "cancelled" for row in rows)


@pytest.mark.integration
async def test_outbox_failure_rolls_back_candidate_queue_task_and_completion(
    reminder_db: Database,
    migrated_database: DatabaseUrls,
) -> None:
    unavailable = AsyncMock(spec=EventLog)
    unavailable.append.side_effect = RuntimeError("outbox unavailable")
    broken = PostgresReminderStore(reminder_db, unavailable)
    clock = FakeClock(SystemClock().now())
    log = PostgresEventLog(reminder_db, clock)
    store = PostgresReminderStore(reminder_db, log)
    duties = PostgresDutyStore(reminder_db, log)

    def jobs() -> list[tuple[object, ...]]:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            return conn.execute(
                """SELECT kind,payload,run_after FROM admin.jobs
                   WHERE owner_id=%s AND kind IN ('bot.reminder.wake','duty.run') ORDER BY id""",
                (ALICE.user_id,),
            ).fetchall()

    with pytest.raises(RuntimeError, match="outbox unavailable"):
        await propose(broken)
    with pytest.raises(RuntimeError, match="abort"):
        async with reminder_db.unit_of_work(ALICE) as unit:
            await store.propose(ALICE, DRAFT, lease_epoch=0, bot_version=1, work=unit)
            raise RuntimeError("abort")
    assert not await store.reminders(ALICE, PROJECT, BOT)
    await propose(store)
    with pytest.raises(RuntimeError, match="outbox unavailable"):
        await broken.decide(ALICE, PROJECT, ID, "confirm", 1, NOW)
    assert not jobs()
    scheduled = await store.decide(ALICE, PROJECT, ID, "confirm", 1, NOW)
    with pytest.raises(RuntimeError, match="outbox unavailable"):
        await broken.wake(ALICE, ID, TASK, DUE)
    assert await store.reminders(ALICE, PROJECT, BOT) == [scheduled]
    with pytest.raises(DutyNotFound):
        await duties.get(ALICE, TASK)
    scheduled_job = ("bot.reminder.wake", {"reminder_id": str(ID)}, DUE)
    assert jobs() == [scheduled_job]
    await store.wake(ALICE, ID, TASK, DUE)
    assert jobs() == [scheduled_job, ("duty.run", {"task_id": str(TASK)}, DUE)]
    await duties.claim(ALICE, TASK, LEASE, DUE)
    with pytest.raises(RuntimeError, match="outbox unavailable"):
        await PostgresDutyStore(reminder_db, unavailable).finish(
            ALICE, TASK, LEASE, "done", {"advice": "private"}, DUE
        )
    assert (await duties.get(ALICE, TASK)).status == "running"
    await duties.finish(ALICE, TASK, LEASE, "failed", None, DUE)
    changes = [
        e.payload
        for e in await log.list(ALICE, scope_id=PROJECT)
        if e.type == "research.reminder.changed"
    ]
    assert changes == [{"id": str(ID)}] * 4
    async with reminder_db.tenant_transaction(BOB) as conn:
        assert not await conn.fetch("SELECT id FROM public.bot_reminders WHERE id=$1", ID)
        assert not await conn.fetch(
            "SELECT position FROM public.bot_reminder_refs WHERE reminder_id=$1", ID
        )


@pytest.mark.integration
def test_upgrade_and_downgrade_reminder_tables(
    database_urls: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0079")
        command.upgrade(config, "0080")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("""
                SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,t.tgname
                FROM pg_class c JOIN pg_trigger t ON t.tgrelid=c.oid
                WHERE c.relname IN ('bot_reminders','bot_reminder_refs')
                    AND t.tgname=c.relname || '_owner_immutable'
                ORDER BY c.relname
            """).fetchall() == [
                ("bot_reminder_refs", True, True, "bot_reminder_refs_owner_immutable"),
                ("bot_reminders", True, True, "bot_reminders_owner_immutable"),
            ]
        command.downgrade(config, "0079")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("""
              SELECT to_regclass('public.bot_reminders'),to_regclass('public.bot_reminder_refs'),
                  to_regclass('public.tasks_research_budget_idx')
            """).fetchone() == (None, None, None)
