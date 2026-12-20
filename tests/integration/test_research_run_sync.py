"""Run links, worker receipts, chronological timeline and heartbeat reconciliation."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.gateway.routes import research_queue, research_runs
from mantle.research.queue import Queues
from mantle.research.runs import Runs
from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_protocol import StopRequest
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import Event
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import QueueChanged, QueueNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import InvalidRun, RunInfo, RunNotFound


async def test_worker_ownership_stale_attempt_and_exit(
    research_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = PostgresResearchStore(research_db)
    store = PostgresQueueStore(research_db)
    info = PostgresRunInfoStore(research_db)
    queues = Queues(store, archive, lambda: uid(320), lambda: NOW, runs=info)
    other = SCOPE + "-other"
    with pytest.raises(QueueNotFound):
        await queues.submit(ME, other, VARIANT, "train", "/work")
    assert await store.items(ME, other) == []
    item, _ = await queues.submit(ME, SCOPE, VARIANT, "train", "/work")
    claim = await store.transition(
        ME, item.id, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
    )
    await info.save(ME, RunInfo(RUN, VARIANT, item.id), NOW)
    await info.save(ME, RunInfo(SECOND, VARIANT), NOW)
    with pytest.raises(QueueNotFound):
        await queues.started(ME, item.id, SECOND)
    started = await queues.started(ME, item.id, RUN)
    assert (await queues.started(ME, item.id, RUN)) == started
    with pytest.raises(QueueNotFound):
        await queues.finished(ME, item.id, 1, SECOND)
    with pytest.raises(QueueChanged):
        await store.transition(
            ME, item.id, ("running",), "done", LATER, expected_version=claim.version
        )
    with pytest.raises(RunNotFound):
        await info.save(ME, RunInfo(SECOND, VARIANT, item.id), LATER)
    with pytest.raises(QueueNotFound):
        await store.transition(ME, item.id, ("running",), "done", LATER, run_id=SECOND)
    done = await queues.finished(ME, item.id, 137, RUN)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(research_clock=SimpleNamespace(now=lambda: LATER))
        )
    )
    monkeypatch.setattr(research_queue, "identity_database", AsyncMock(return_value=research_db))
    await research_queue._close_after_exit(request, ME, replace(done, run_id=SECOND), 137)
    await research_queue._close_after_exit(request, ME, done, 137)
    assert (await info.get(ME, RUN)).end_reason == "crashed"
    assert (await info.get(ME, SECOND)).end_reason is None
    experiments = PostgresExperimentStore(research_db)
    assert (await experiments.get(ME, RUN)).status == "crashed"
    assert (await experiments.get(ME, SECOND)).status == "running"


async def test_run_reconciliation_and_timeline(research_db: Database) -> None:
    experiments = PostgresExperimentStore(research_db)
    info = PostgresRunInfoStore(research_db)
    archive = PostgresResearchStore(research_db)
    runs = Runs(info, archive, lambda: NOW + timedelta(minutes=11))
    old = await info.save(ME, RunInfo(RUN, VARIANT), NOW)
    active = await info.save(ME, RunInfo(SECOND, VARIANT), NOW)
    assert await info.open_runs(THEM) == []
    await experiments.log(ME, SECOND, [], LATER)
    assert [r.experiment_id for r in await runs.reconcile(ME, experiments)] == [RUN]
    assert (await info.get(ME, RUN)).end_reason == "crashed"
    assert await info.open_runs(ME) == [active]
    assert await runs.reconcile(ME, experiments) == []
    with pytest.raises(InvalidRun):
        await info.save(ME, old, LATER)
    events = PostgresEventStore(research_db)
    first, _ = await events.add(ME, Event(uid(321), SCOPE, "exp.run.stage", "sdk", RUN, seq=9), NOW)
    await events.add(ME, Event(uid(322), SCOPE, "exp.run.error", "supervisor", RUN, seq=1), LATER)
    assert await events.events(ME, run_id=RUN, timeline=True, limit=1) == [first]
    assert await events.events(ME, run_id=RUN, scope_id=SCOPE + "-other", timeline=True) == []


async def test_worker_registration_and_exit_with_delivered_stop(
    research_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(research_clock=SimpleNamespace(now=lambda: LATER))
        )
    )
    principal = SimpleNamespace(tenant=lambda: ME)
    for module in (research_runs, research_queue):
        monkeypatch.setattr(module, "identity_database", AsyncMock(return_value=research_db))
    archive = PostgresResearchStore(research_db)
    info = PostgresRunInfoStore(research_db)
    runs = Runs(info, archive, lambda: NOW)
    store = PostgresQueueStore(research_db)
    queues = Queues(store, archive, lambda: uid(330), lambda: NOW, runs=info)
    item, _ = await queues.submit(ME, SCOPE, VARIANT, "train", "/work")
    await store.transition(
        ME, item.id, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
    )
    register = research_runs.RegisterBody(
        variant_id=VARIANT, queue_item_id=item.id, launched_by={"kind": "user", "via": "queue"}
    )
    await research_runs.register_run(request, RUN, register, principal, runs)
    assert (await store.get_item(ME, item.id)).state == "dispatching"
    started = await research_queue.started(
        item.id, research_queue.StartedBody(run_id=RUN), principal, queues
    )
    assert started.state == "running" and started.run_id == RUN
    await research_runs.register_run(request, RUN, register, principal, runs)
    auto = PostgresAutoStore(research_db)
    await auto.request_stop(
        ME,
        StopRequest(
            uid(331), SCOPE, RUN, item.id, "user stop", {"kind": "user"}, "delivered", DEVICE
        ),
        NOW,
    )
    # Same item across retries. A newer but unrelated receipt must not win.
    await auto.request_stop(
        ME,
        StopRequest(
            uid(332),
            SCOPE,
            SECOND,
            item.id,
            "old rule",
            {"kind": "rule", "id": str(uid(333))},
            "delivered",
            DEVICE,
        ),
        LATER,
    )
    await research_queue.finished(
        request, item.id, research_queue.FinishedBody(run_id=RUN, exit_code=-15), principal, queues
    )
    assert (await info.get(ME, RUN)).end_reason == "stopped_by_user"
    assert (await PostgresExperimentStore(research_db).get(ME, RUN)).status == "finished"
