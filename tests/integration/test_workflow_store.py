"""The workflow state machine against both the memory store and PostgreSQL."""

import asyncio
from datetime import timedelta

import psycopg
import pytest
from conftest import psycopg_url
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from test_task_store import world as world
from test_trigger_store import account as account
from test_trigger_store import pg_world

from mantle.automation.graph import WorkflowChanges, WorkflowDefinition, WorkflowSignal
from mantle.automation.workflows import WorkflowEngine
from mantle.runtime.tasks import TaskService
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import RecordDraft
from mantle.substrate.tasks_protocol import TaskFilter, Transition
from mantle.substrate.trigger_work import leader
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_protocol import UsageEntry
from mantle.substrate.workflows import PostgresWorkflowStore
from mantle.substrate.workflows_fakes import InMemoryWorkflowStore
from mantle.substrate.workflows_protocol import WorkflowConflict, WorkflowMissing
from mantle.worker import inbox_worker, workflow_worker

NOTICE = {"kind": "notify", "id": "report", "text": "private-notice-text"}
DELAY = {"kind": "wait", "id": "later", "seconds": 3}


def definition(*nodes, stop=None):
    return WorkflowDefinition.model_validate(
        {"name": "Research", "graph": {"nodes": nodes, "stop": stop or {}}}
    )


def task(bot):
    return {"kind": "task", "id": "bot", "bot_id": str(bot), "task_template": {"title": "Classify"}}


def approval(bot):
    return {
        "kind": "approval",
        "id": "decision",
        "bot_id": str(bot),
        "summary": "Release report?",
        "timeout_seconds": 10,
    }


def clear_workflows(dsn, owners):
    with psycopg.connect(psycopg_url(dsn)) as conn:
        for sql in (
            "DELETE FROM public.notifications WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.approvals WHERE workflow_run_id IS NOT NULL AND owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.workflow_runs WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.workflows WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[])",
        ):
            conn.execute(sql, (owners,))


@pytest.fixture(autouse=True)
def cleanup_flows(request):
    yield
    if request.node.get_closest_marker("integration"):
        clear_workflows(
            request.getfixturevalue("migrated_database").admin, [ALICE.user_id, BOB.user_id]
        )


@pytest.fixture
def engine(world: World, request):
    if isinstance(world.events, InMemoryEventLog):
        store = InMemoryWorkflowStore(world.events)
    else:
        store = PostgresWorkflowStore(request.getfixturevalue("task_db"), world.events)
    return WorkflowEngine(store, world.tasks, world.bots, world.clock, world.id)


async def test_run_pinning_recovery_and_tenant_boundaries(engine, world):
    bot = await world.bot(ALICE, "worker")
    store = engine.store
    with pytest.raises(WorkflowMissing):
        await engine.create(BOB, definition(task(bot)))
    item = await engine.create(ALICE, definition(task(bot), NOTICE))
    assert await store.get(BOB, item.id) is None
    assert await store.definitions(BOB) == []
    assert await store.definitions(ALICE) == [item]
    with pytest.raises(WorkflowMissing):
        await engine.start(BOB, item.id, {})
    run = await engine.start(ALICE, item.id, {"text": "private-workflow-input"})
    assert await store.run(BOB, run.id) is None
    with pytest.raises(WorkflowMissing):
        await engine.cancel(BOB, run.id)
    changed = await engine.change(
        ALICE, item.id, WorkflowChanges(version=1, enabled=False, graph=definition(DELAY).graph)
    )
    with pytest.raises(WorkflowConflict):
        await engine.start(ALICE, item.id, {})
    with pytest.raises(WorkflowConflict):
        await engine.change(ALICE, item.id, WorkflowChanges(version=1, name="Old"))
    await engine.change(ALICE, item.id, WorkflowChanges(version=changed.version), delete=True)
    assert await store.definitions(ALICE) == []
    a, b = await asyncio.gather(*(engine.advance(ALICE, run.id, 1) for _ in range(2)))
    assert a == b and a.workflow_version == 1 and a.status == "waiting"
    [child] = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert child.workflow_run_id == run.id and child.untrusted_handoff
    assert (await store.input_for(ALICE, child.id))["inputs"] == run.inputs
    assert not await store.input_for(BOB, child.id)
    service = TaskService(world.tasks, world.clock, world.id)
    started = await service.start_next(ALICE, bot)
    assert f"task:{child.id}" in started.tainted_by
    await service.move(ALICE, child.id, Transition("done"), lease=started)
    world.clock.advance(timedelta(seconds=1))
    resumed = await engine.advance(ALICE, run.id, a.revision)
    assert resumed.active_nodes == ("report",)
    done = await engine.advance(ALICE, run.id, resumed.revision)
    assert done.status == "done"
    step = done.steps[-1]
    assert await store.notice(ALICE, step.id) == NOTICE["text"]
    assert await store.notice(BOB, step.id) is None
    assert "private-" not in repr(await world.events.list(ALICE))
    assert (await engine.inspect(ALICE, run.id)) == done


async def test_atomic_effect_and_wake_rollback(engine, world, monkeypatch):
    bot = await world.bot(ALICE, "retry")
    item = await engine.create(ALICE, definition(task(bot)))
    run = await engine.start(ALICE, item.id, {})
    persist = engine.store.persist

    async def broken(*args, **kwargs):
        await persist(*args, **kwargs)
        raise RuntimeError("simulated process failure")

    with monkeypatch.context() as patch:
        patch.setattr(engine.store, "persist", broken)
        with pytest.raises(RuntimeError, match="simulated"):
            await engine.advance(ALICE, run.id, 1)
    assert await engine.inspect(ALICE, run.id) == run
    assert not await world.tasks.list_tasks(ALICE, TaskFilter())
    after = await engine.advance(ALICE, run.id, 1)
    assert len(after.steps) == 1 and after.steps[0].task_id
    stopped = await engine.cancel(ALICE, run.id)
    assert stopped.status == "cancelled"
    assert (await world.tasks.get(ALICE, after.steps[0].task_id)).status == "cancelled"


async def test_approval_expiry_and_cancellation(engine, world):
    bot = await world.bot(ALICE, "reviewer")
    item = await engine.create(ALICE, definition(approval(bot), NOTICE))
    run = await engine.start(ALICE, item.id, {})
    waiting = await engine.advance(ALICE, run.id, run.revision)
    key = waiting.steps[0].approval_id
    async with engine.store.unit(BOB) as unit:
        assert (
            await engine.store.decision(BOB, key, run.id, world.clock.now(), unit, cancel=True)
            == "missing"
        )
    with pytest.raises(WorkflowConflict):
        await engine.signal(
            ALICE, run.id, WorkflowSignal(name="approve", node_id="decision", attempt=1)
        )
    world.clock.advance(timedelta(seconds=10))
    expired = await engine.advance(ALICE, run.id, waiting.revision)
    assert expired.stop == {"reason": "approval_expired"} and expired.status == "failed"
    second = await engine.start(ALICE, item.id, {})
    other = await engine.advance(ALICE, second.id, 1)
    await engine.cancel(ALICE, second.id)
    async with engine.store.unit(ALICE) as unit:
        assert (
            await engine.store.decision(
                ALICE, other.steps[0].approval_id, second.id, world.clock.now(), unit
            )
            == "cancelled"
        )


@pytest.mark.integration
async def test_job_restart_notice_and_approval_decision(task_db):
    world, _ = pg_world(task_db)
    engine = WorkflowEngine(
        PostgresWorkflowStore(task_db, world.events), world.tasks, world.bots, world.clock, world.id
    )
    task_db.inbox_enabled = True
    bot = await world.bot(ALICE, "after")
    item = await engine.create(ALICE, definition(DELAY, approval(bot), NOTICE))
    run = await engine.start(ALICE, item.id, {"note": "private-flow"})

    async def restart():
        return await workflow_worker(task_db, world.clock).run_once()

    assert await restart() == 1
    assert await restart() == 0
    world.clock.advance(timedelta(seconds=3))
    assert await restart() == 1
    assert await restart() == 1
    waiting = await engine.inspect(ALICE, run.id)
    key = waiting.steps[-1].approval_id
    access = PostgresDeviceAccessStore(task_db, world.clock)
    decided = await access.decide(ALICE, key, True, False, world.id(), world.clock.now())
    assert decided.status == "approved" and not decided.remember
    world.clock.advance(timedelta(seconds=1))
    assert await restart() == 1
    task_db.inbox_enabled = False
    assert await restart() == 1
    task_db.inbox_enabled = True
    assert (await engine.inspect(ALICE, run.id)).status == "done"
    inbox = inbox_worker(task_db, world.clock)
    for _ in range(6):
        if not await inbox.run_once():
            break
    notices, _ = await PostgresInboxStore(task_db, world.events).page(
        ALICE, "inbox", world.clock.now()
    )
    assert any(n.kind == "workflow.notice" and n.body == NOTICE["text"] for n in notices)
    async with task_db.tenant_transaction(ALICE) as conn:
        data = await conn.fetchval(
            "SELECT graph::text||inputs::text||variables::text FROM public.workflow_runs WHERE id=$1",
            run.id,
        )
        assert "sealed" in data and "private-" not in data


@pytest.mark.integration
async def test_exhausted_wake_recovers_under_leader_and_cancels_child(task_db, migrated_database):
    world, _ = pg_world(task_db)
    engine = WorkflowEngine(
        PostgresWorkflowStore(task_db, world.events), world.tasks, world.bots, world.clock, world.id
    )
    bot = await world.bot(ALICE, "worker")
    item = await engine.create(ALICE, definition(task(bot), NOTICE))
    run = await engine.start(ALICE, item.id, {})
    waiting = await engine.advance(ALICE, run.id, 1)
    child = waiting.steps[0].task_id
    now = world.clock.now()
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        # A stale first revision and the current one both lost their final lease.
        jobs = conn.execute(
            """
            UPDATE admin.jobs SET attempts=max_attempts, locked_until=%s
            WHERE kind='workflow.wake' AND owner_id=%s AND payload->>'run_id'=%s
            RETURNING id
        """,
            (now + timedelta(seconds=4), ALICE.user_id, str(run.id)),
        ).fetchall()
        assert len(jobs) == 2
    async with leader(task_db, 12) as held:
        assert await held.recover_workflows(now) == 0
    world.clock.advance(timedelta(seconds=5))
    async with leader(task_db, 11) as other:
        assert await other.recover_workflows(world.clock.now()) == 0
    async with leader(task_db, 12) as held:
        assert await held.recover_workflows(world.clock.now()) == 2
        assert await held.recover_workflows(world.clock.now()) == 0
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        fresh = conn.execute(
            """
            SELECT id FROM admin.jobs WHERE kind='workflow.exhausted' AND owner_id=%s
        """,
            (ALICE.user_id,),
        ).fetchall()
        assert len(fresh) == 2 and set(jobs).isdisjoint(fresh)
    worker = workflow_worker(task_db, world.clock)
    for _ in range(3):
        if not await worker.run_once():
            break
    result = await engine.inspect(ALICE, run.id)
    assert result.status == "failed" and result.stop == {"reason": "wake_exhausted"}
    assert (await world.tasks.get(ALICE, child)).status == "cancelled"


@pytest.mark.integration
async def test_record_tool_and_actual_usage_stop(task_db, migrated_database):
    world, _ = pg_world(task_db)
    engine = WorkflowEngine(
        PostgresWorkflowStore(task_db, world.events), world.tasks, world.bots, world.clock, world.id
    )
    bot = await world.bot(ALICE, "audit")
    scope = (await world.bots.get(ALICE, bot)).scope_id
    try:
        record = await PostgresRecordStore(task_db, world.events).create(
            ALICE,
            RecordDraft(world.id(), scope, "note", {"text": "field value"}),
            world.clock.now(),
        )
        read = {
            "kind": "tool",
            "id": "read_note",
            "tool": "records.get",
            "args": {"record_id": str(record.id), "field": "text"},
        }
        with pytest.raises(WorkflowMissing):
            await engine.create(BOB, definition(read))
        item = await engine.create(
            ALICE, definition(read, task(bot), NOTICE, stop={"max_tokens": 10})
        )
        run = await engine.start(ALICE, item.id, {})
        first = await engine.advance(ALICE, run.id, 1)
        assert first.variables["read_note"]["value"] == "field value"
        second = await engine.advance(ALICE, run.id, 2)
        usage = PostgresUsageStore(task_db, world.events)
        child = second.steps[-1].task_id
        assert (await usage.workflow_budget(ALICE, child)).remaining == 10
        assert await usage.workflow_budget(BOB, child) is None
        await usage.block_workflow_budget(BOB, run.id)
        assert (await usage.workflow_budget(ALICE, child)).remaining == 10
        await usage.record(
            ALICE,
            UsageEntry(
                world.clock.now(),
                world.id(),
                "user",
                "test",
                "ok",
                input_tokens=10,
                task_id=second.steps[-1].task_id,
            ),
        )
        assert (await usage.workflow_budget(ALICE, child)).remaining == 0
        assert (await engine.inspect(ALICE, run.id)).spent_tokens == 10
        world.clock.advance(timedelta(seconds=1))
        done = await engine.advance(ALICE, run.id, 3)
        assert done.stop == {"reason": "token_budget"}
        blocked = await engine.start(ALICE, item.id, {})
        await engine.advance(ALICE, blocked.id, 1)
        pending = await engine.advance(ALICE, blocked.id, 2)
        await usage.block_workflow_budget(ALICE, blocked.id)
        world.clock.advance(timedelta(seconds=1))
        stopped = await engine.advance(ALICE, blocked.id, 3)
        assert stopped.stop == {"reason": "token_budget"} and stopped.spent_tokens == 0
        assert (await world.tasks.get(ALICE, pending.steps[-1].task_id)).status == "cancelled"
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.usage_records WHERE owner_id=%s",
                "DELETE FROM public.usage_hourly WHERE owner_id=%s",
                "DELETE FROM public.records WHERE owner_id=%s",
            ):
                conn.execute(sql, (ALICE.user_id,))
