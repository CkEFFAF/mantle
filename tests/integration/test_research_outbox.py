"""Project change notifications commit with their source and carry opaque keys only."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from research_fixtures import DEVICE, IDEA, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db
from test_research_auto_store import auto_db as auto_db
from test_research_rules_store import ENTRY
from test_research_rules_store import docs_db as docs_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog, PostgresOutbox
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_protocol import AutoNotFound, AutoRule, Firing
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import Event
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import Baseline, Finding
from mantle.substrate.research_findings_protocol import TestEval as Evaluation
from mantle.substrate.research_protocol import Idea, ResearchNotFound, Variant
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import QueueChanged, QueueItem
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_rules_protocol import ResearchDoc
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

pytestmark = pytest.mark.integration


async def test_research_event_failure_rolls_back_the_mutation(research_db: Database) -> None:
    log = AsyncMock(spec=EventLog)
    log.append.side_effect = RuntimeError("event log unavailable")
    archive = PostgresResearchStore(research_db, log)
    with pytest.raises(RuntimeError, match="event log unavailable"):
        await archive.save_idea(ME, Idea(uid(42), SCOPE, "test", "Not saved"), NOW)
    with pytest.raises(ResearchNotFound):
        await archive.get_idea(ME, uid(42))


async def test_project_outbox_preserves_order_and_deduplicates(research_db: Database) -> None:
    log = PostgresEventLog(research_db, FakeClock(SystemClock().now()))
    outbox = PostgresOutbox(research_db)
    cursor = await outbox.watermark()
    archive = PostgresResearchStore(research_db, log)
    await archive.save_idea(ME, Idea(uid(41), SCOPE, "test", "Synthetic private title"), NOW)
    await archive.save_variant(ME, Variant(uid(42), IDEA, "v2", "Private"), NOW)
    events = PostgresEventStore(research_db, log)
    draft = Event(uid(43), SCOPE, "exp.run.stage", "sdk", RUN, seq=1, payload={"note": "private"})
    assert (await events.add(ME, draft, NOW))[1]
    assert not (await events.add(ME, draft, LATER))[1]
    queue = PostgresQueueStore(research_db, log)
    item = QueueItem(uid(44), SCOPE, VARIANT, "private command", "/work")
    await queue.submit(ME, item, NOW)
    with pytest.raises(QueueChanged):
        await queue.reorder(ME, SCOPE, 0, [item.id])
    await queue.transition(
        ME, item.id, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
    )
    runs = PostgresRunInfoStore(research_db, log)
    finished = RunInfo(RUN, VARIANT, end_reason="failed", end_note="private")
    await runs.save(ME, finished, NOW)
    await runs.save(ME, replace(finished, outcome="invalid"), LATER)

    assert await log.list(THEM) == []
    visible = [item.event for item in await outbox.events_since(cursor)]
    assert all(event.owner.id == ME.user_id and event.scope_id == SCOPE for event in visible)
    assert [(event.type, event.payload) for event in visible] == [
        ("research.idea.changed", {"id": str(uid(41))}),
        ("research.variant.changed", {"id": str(uid(42))}),
        ("exp.run.stage", {"id": str(uid(43))}),
        ("research.queue.changed", {"revision": 1}),
        ("research.queue.changed", {"revision": 2}),
        ("research.queue.dispatched", {"id": str(item.id)}),
        ("research.run.ended", {"id": str(RUN), "end_reason": "failed"}),
    ]


async def test_evaluation_and_evidence_events_exclude_private_material(
    research_db: Database,
) -> None:
    log = PostgresEventLog(research_db, FakeClock(SystemClock().now()))
    store = PostgresFindingStore(research_db, log)
    finding = Finding(uid(51), SCOPE, "F-01", "result", "Private finding")
    baseline = Baseline(
        uid(52),
        SCOPE,
        "B-01",
        "Method",
        "reported",
        "fold",
        "val",
        citation="Private citation",
        metrics={"recall": 0.9},
    )
    await store.save_finding(ME, finding, NOW)
    await store.save_baseline(ME, baseline, NOW)
    live = await store.request_test_eval(ME, Evaluation(uid(53), VARIANT, RUN, {"step": 3}), NOW)
    approved = await store.save_test_eval(
        ME, replace(live, state="approved", decided_at=NOW), expected=1
    )
    await store.save_test_eval(
        ME, replace(approved, state="done", metrics={"r": 1}, executed_at=LATER), expected=2
    )
    assert [(event.type, event.payload) for event in await log.list(ME, scope_id=SCOPE)] == [
        ("research.finding.changed", {"id": str(finding.id)}),
        ("research.baseline.changed", {"id": str(baseline.id)}),
        ("research.test_eval.requested", {"id": str(live.id)}),
        ("research.test_eval.completed", {"id": str(live.id)}),
    ]


async def test_auto_only_publishes_a_committed_firing_once(auto_db: Database) -> None:
    log = PostgresEventLog(auto_db, FakeClock(SystemClock().now()))
    store = PostgresAutoStore(auto_db, log)
    rule = AutoRule(uid(61), SCOPE, "Private rule", {"kind": "exp.run.error"}, ({"do": "notify"},))
    await store.save_rule(ME, rule, NOW)
    pending = Firing(uid(62), rule.id, uid(63), "error", "failed", ({"interrupted": True},))
    assert await store.record(ME, pending, NOW)
    assert await log.list(ME, scope_id=SCOPE) == []
    done = replace(pending, outcome="done", actions=({"do": "notify", "ok": True},))
    await store.finish_firing(ME, done)
    with pytest.raises(AutoNotFound):
        await store.finish_firing(ME, done)
    assert [(event.type, event.payload) for event in await log.list(ME, scope_id=SCOPE)] == [
        ("research.auto.fired", {"id": str(done.id)}),
    ]


async def test_only_actual_document_revisions_are_published(docs_db: Database) -> None:
    log = PostgresEventLog(docs_db, FakeClock(SystemClock().now()))
    store = PostgresRuleStore(docs_db, log)
    doc = await store.save_doc(ME, ResearchDoc(uid(71), SCOPE, ENTRY, "D-01", "domain"), NOW)
    assert await store.bump_revision(ME, ENTRY, NOW) == []
    assert await store.bump_revision(ME, ENTRY, LATER)
    assert [(event.type, event.payload) for event in await log.list(ME, scope_id=SCOPE)] == [
        ("research.doc.revised", {"id": str(doc.id)}),
    ]
