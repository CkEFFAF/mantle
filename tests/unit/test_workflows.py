"""Deterministic restart, replay, wait and stop behavior."""

import asyncio
from datetime import timedelta
from itertools import count
from uuid import UUID

import pytest

from mantle.automation.graph import WorkflowChanges, WorkflowDefinition, WorkflowSignal
from mantle.automation.workflows import WorkflowEngine
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskFilter
from mantle.substrate.workflows_fakes import InMemoryWorkflowStore
from mantle.substrate.workflows_protocol import WorkflowConflict, WorkflowMissing

CTX = TenantContext(UUID(int=21))
BOT = UUID(int=22)
RECORD = UUID(int=23)
READ = {"record_id": str(RECORD), "field": "score"}
METRIC = {**READ, "op": "gte", "value": 0.9}
NOTE = {"kind": "notify", "id": "note", "text": "Finished"}
TASK = {
    "kind": "task",
    "id": "agent",
    "bot_id": str(BOT),
    "task_template": {"title": "Process report"},
}
APPROVAL = {
    "kind": "approval",
    "id": "check",
    "bot_id": str(BOT),
    "summary": "Proceed?",
    "timeout_seconds": 60,
}
SIGNAL = {"kind": "wait", "id": "gate", "signal": "release", "condition": "signal.ok == true"}
WAIT = {"kind": "wait", "id": "timer", "seconds": 5}
JOIN = {"kind": "join", "id": "barrier"}


def definition(*nodes, stop=None):
    return WorkflowDefinition.model_validate(
        {"name": "Pipeline", "graph": {"nodes": nodes, "stop": stop or {}}}
    )


@pytest.fixture
async def engine():
    clock = FakeClock()
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    await bots.create(
        CTX, BotDraft(BOT, "worker", "Worker", "#abcdef", sample_template()), clock.now()
    )
    store = InMemoryWorkflowStore(events)
    store.records[CTX.user_id, RECORD] = {"score": 0.75}
    tasks = InMemoryTaskStore(events, lambda ctx, bot: (3, "active"))
    ids = count(100)
    return WorkflowEngine(store, tasks, bots, clock, lambda: UUID(int=next(ids)))


async def begin(engine, *nodes, stop=None):
    item = await engine.create(CTX, definition(*nodes, stop=stop))
    return await engine.start(CTX, item.id, {"mode": "fast"})


async def drain(engine, run):
    for _ in range(40):
        if not run.wake_at or run.wake_at > engine.clock.now():
            return run
        # Discard all process-local state before each new step.
        fresh = WorkflowEngine(engine.store, engine.tasks, engine.bots, engine.clock, engine.ids)
        current = await fresh.advance(CTX, run.id, run.revision)
        replay = await fresh.advance(CTX, run.id, run.revision)
        assert current == replay
        run = current
    raise AssertionError("Workflow did not yield")


@pytest.mark.parametrize(
    "nodes",
    [
        [],
        [NOTE, NOTE],
        [JOIN],
        [{"kind": "parallel", "id": "p", "branches": [[WAIT], [NOTE]]}],
        [{"kind": "loop", "id": "again", "max_iterations": 0, "body": [NOTE]}],
        [
            {
                "kind": "loop",
                "id": "again",
                "max_iterations": 100,
                "body": [{**NOTE, "id": f"n{i}"} for i in range(6)],
            }
        ],
        [{"kind": "branch", "id": "a", "condition": "bad()", "if_true": [NOTE]}],
        [{**WAIT, "signal": "go"}],
        [{"kind": "tool", "id": "exec", "tool": "shell.exec", "args": READ}],
        [{"kind": "wait", "id": "oops", "seconds": True}],
        [{**NOTE, "id": "bad.name"}],
    ],
)
def test_invalid_graph_is_rejected(nodes):
    with pytest.raises(ValueError):
        definition(*nodes)


async def test_pinned_graph_parallel_join_bounded_loop_and_restart(engine):
    loop = {
        "kind": "loop",
        "id": "repeat",
        "max_iterations": 5,
        "until": "iteration >= 2",
        "body": [NOTE],
    }
    group = {"kind": "parallel", "id": "fork", "branches": [[WAIT], [SIGNAL]]}
    choice = {
        "kind": "branch",
        "id": "choose",
        "condition": 'inputs.mode == "fast"',
        "if_true": [loop],
        "if_false": [TASK],
    }
    run = await begin(engine, group, JOIN, choice)
    await engine.change(
        CTX, run.workflow_id, WorkflowChanges(version=1, graph=definition(TASK).graph)
    )
    run = await drain(engine, run)
    assert run.active_nodes == ("timer", "gate") and run.status == "waiting"
    token = WorkflowSignal(node_id="gate", attempt=1, name="release", payload={"ok": True})
    for invalid in (
        token.model_copy(update={"attempt": 2}),
        token.model_copy(update={"payload": {"ok": False}}),
    ):
        with pytest.raises(WorkflowConflict):
            await engine.signal(CTX, run.id, invalid)
    run = await engine.signal(CTX, run.id, token)
    assert run.active_nodes == ("timer",)
    with pytest.raises(WorkflowConflict):
        await engine.signal(CTX, run.id, token)
    engine.clock.advance(timedelta(seconds=5))
    run = await drain(engine, run)
    assert run.status == "done" and run.workflow_version == 1
    assert [s.attempt for s in run.steps if s.node_id == "note"] == [1, 2]
    assert [s.kind for s in run.steps[:5]] == ["parallel", "wait", "wait", "join", "branch"]
    assert not await engine.tasks.list_tasks(CTX, TaskFilter())
    events = await engine.store.events.list(CTX, types={"workflow.run_ended"})
    assert len(events) == 1


async def test_tool_and_metric_terminate_loop(engine):
    read = {"kind": "tool", "id": "read", "tool": "records.get", "args": READ}
    loop = {
        "kind": "loop",
        "id": "cycles",
        "metric": METRIC,
        "max_iterations": 3,
        "body": [read, WAIT],
    }
    run = await drain(engine, await begin(engine, loop))
    assert run.variables["read"]["value"] == 0.75
    engine.store.records[CTX.user_id, RECORD]["score"] = 1
    engine.clock.advance(timedelta(seconds=6))
    run = await drain(engine, run)
    assert run.status == "done" and run.variables["cycles"]["iteration"] == 1
    observed = await drain(
        engine, await begin(engine, {"kind": "wait", "id": "watch", "metric": METRIC})
    )
    assert observed.status == "done"


@pytest.mark.parametrize("reason", ["token_budget", "metric", "deadline", "inactive_owner"])
async def test_hard_stop_prevents_next_effect_and_cancels_inflight_child(engine, reason):
    stop = {
        "max_tokens": 20,
        "metric": METRIC,
        "deadline": engine.clock.now() + timedelta(minutes=5),
    }
    run = await drain(engine, await begin(engine, TASK, NOTE, stop=stop))
    assert len(run.steps) == 1
    if reason == "token_budget":
        engine.store.tokens[CTX.user_id, run.id] = 20
    if reason == "metric":
        engine.store.records[CTX.user_id, RECORD]["score"] = 1.0
    if reason == "inactive_owner":
        engine.store.inactive.add(CTX.user_id)
    engine.clock.advance(timedelta(seconds=301 if reason == "deadline" else 2))
    run = await drain(engine, run)
    assert run.ended_at and run.stop["reason"] == reason
    assert len(run.steps) == 1 and run.steps[0].status == "cancelled"
    assert (await engine.tasks.get(CTX, run.steps[0].task_id)).status == "cancelled"


async def test_approval_cannot_be_forged_by_signal_and_expires(engine):
    run = await drain(engine, await begin(engine, APPROVAL, NOTE))
    with pytest.raises(WorkflowConflict):
        await engine.signal(CTX, run.id, WorkflowSignal(node_id="check", attempt=1, name="approve"))
    engine.clock.advance(timedelta(seconds=60))
    run = await drain(engine, run)
    assert run.status == "failed" and run.stop["reason"] == "approval_expired"
    assert len(run.steps) == 1


async def test_signal_timeout_and_cancellation_are_terminal(engine):
    run = await drain(engine, await begin(engine, {**SIGNAL, "timeout_seconds": 10}, NOTE))
    engine.clock.advance(timedelta(seconds=10))
    run = await drain(engine, run)
    assert run.status == "failed" and run.stop["reason"] == "timeout"
    group = {"kind": "parallel", "id": "fork", "branches": [[TASK], [APPROVAL]]}
    run = await drain(engine, await begin(engine, group, JOIN))
    ended = await engine.cancel(CTX, run.id)
    assert (await engine.cancel(CTX, run.id)) == ended
    assert ended.status == "cancelled" and ended.wake_at is None
    assert all(s.status == "cancelled" for s in ended.steps[1:])
    assert engine.store.reviews[CTX.user_id, run.id, ended.steps[-1].approval_id][0] == "cancelled"


async def test_redelivery_does_not_duplicate_child_and_missing_field_fails_closed(engine):
    run = await begin(engine, TASK)
    a, b = await asyncio.gather(*(engine.advance(CTX, run.id, 1) for _ in range(2)))
    assert a == b and len(await engine.tasks.list_tasks(CTX, TaskFilter())) == 1
    missing = {
        "kind": "tool",
        "id": "read",
        "tool": "records.get",
        "args": {**READ, "field": "missing"},
    }
    with pytest.raises(WorkflowMissing):
        await begin(engine, missing)
    run = await begin(
        engine,
        {"kind": "branch", "id": "route", "condition": "inputs.missing > 1", "if_true": [NOTE]},
    )
    run = await drain(engine, run)
    assert run.status == "failed" and run.stop["reason"] == "invalid_input"
