"""R-11 research policy and document undo audit across real database transactions."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from itertools import count

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes
from research_fixtures import LATER, ME, NOW, SCOPE, THEM, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db
from test_research_auto_store import RUN
from test_research_auto_store import auto_db as auto_db
from test_research_reports_store import DOC, REPORT, SNAP, TABLE_REF
from test_research_reports_store import report_db as report_db
from test_research_rules_store import BOT, ENTRY
from test_research_rules_store import docs_db as docs_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.actions_protocol import (
    Action,
    ActionConflict,
    ActionMissing,
    ActionUnavailable,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_protocol import AutoConflict, AutoRule, Firing, StopRequest
from mantle.substrate.research_doc_undo import undo_doc
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import ClassRule
from mantle.substrate.research_reports import PostgresReportStore
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_rules_protocol import BotRead, ResearchDoc, RuleConflict, StopRule

pytestmark = pytest.mark.integration


@pytest.fixture
async def audit(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[FakeClock]:
    counter = count(720)
    clock = FakeClock(SystemClock().now())
    group_db.action_ids = lambda: uid(next(counter))
    try:
        with research_actor(clock, "user"):
            yield clock
    finally:
        group_db.action_ids = None
        group_db.action_keys = None
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.action_log WHERE owner_id=%s", (ME.user_id,))


async def history(db: Database, tenant: TenantContext = ME) -> list[Action]:
    return await PostgresActionStore(db).page(
        tenant, scope=SCOPE, actor=None, before=None, limit=50
    )


async def undo(
    db: Database,
    action: Action,
    clock: FakeClock,
    tenant: TenantContext = ME,
    *,
    fail: bool = False,
) -> None:
    async def apply(row: Action, inverse: JsonObject, work: UnitOfWork) -> None:
        await undo_doc(db, tenant, row, inverse, work, clock)
        if fail:
            raise RuntimeError("audit rollback")

    await PostgresActionStore(db).undo(tenant, action.id, clock.now(), apply)


async def test_document_undo_is_atomic_private_and_never_reverts_content(
    docs_db: Database, audit: FakeClock, migrated_database: DatabaseUrls
) -> None:
    db = docs_db
    db.action_keys = KeyRing(SecretBytes(b"d" * 32), {})
    events = PostgresEventLog(db, audit)
    store = PostgresRuleStore(db, events)
    doc = await store.save_doc(
        ME, ResearchDoc(uid(701), SCOPE, ENTRY, "D-01", "domain", summary="private original"), NOW
    )
    changed = await store.save_doc(
        ME,
        replace(doc, summary="private modified", priority=3, bot_onboarding=True),
        NOW,
        expected=doc.version,
    )
    with pytest.raises(RuleConflict):
        await store.save_doc(ME, doc, NOW, expected=doc.version)
    await store.mark_read(ME, BotRead(BOT, doc.id, 1, NOW))
    await store.bump_revision(ME, ENTRY, LATER)
    assert await history(db, THEM) == []
    bump, read, edit, created = await history(db)
    assert created.action == "research.doc.create"
    assert read.action == "research.doc.read" and bump.action == "research.doc.revised"
    assert not any(a.undoable for a in (created, read, bump))
    assert edit.action == "research.doc.update" and edit.undoable
    assert (edit.before_version, edit.after_version) == (1, 2)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        row = conn.execute(
            "SELECT a::text, undo ? 'sealed' FROM public.action_log a WHERE owner_id=%s AND id=%s",
            (ME.user_id, edit.id),
        ).fetchone()
        assert row is not None and row[1] and "private" not in row[0]
    with pytest.raises(ActionMissing):
        await undo(db, edit, audit, THEM)
    with pytest.raises(RuntimeError, match="audit rollback"):
        await undo(db, edit, audit, fail=True)
    assert (await store.get_doc(ME, doc.id)).summary == changed.summary
    assert len(await events.list(ME, types={"research.doc.revised"})) == 1
    await undo(db, edit, audit)
    assert await store.get_doc(ME, doc.id) == replace(doc, version=3, revision=2, revised_at=LATER)
    with pytest.raises(ActionUnavailable):
        await undo(db, edit, audit)
    notices = await events.list(ME, types={"research.doc.revised"})
    assert len(notices) == 2 and all(e.payload == {"id": str(doc.id)} for e in notices)


async def test_unsealed_or_stale_document_undo_is_rejected(
    docs_db: Database, audit: FakeClock
) -> None:
    store = PostgresRuleStore(docs_db)
    doc = await store.save_doc(ME, ResearchDoc(uid(702), SCOPE, ENTRY, "D-02", "domain"), NOW)
    await store.save_doc(ME, replace(doc, summary="previous"), NOW, expected=1)
    first, _ = await history(docs_db)
    assert not first.undoable
    docs_db.action_keys = KeyRing(SecretBytes(b"d" * 32), {})
    await store.save_doc(ME, replace(doc, priority=2), NOW, expected=2)
    action = (await history(docs_db))[0]
    current = await store.save_doc(ME, replace(doc, priority=3), NOW, expected=3)
    with pytest.raises(ActionConflict):
        await undo(docs_db, action, audit)
    assert await store.get_doc(ME, doc.id) == current


async def test_rules_and_stop_decisions_are_audited_after_success_only(
    auto_db: Database, audit: FakeClock
) -> None:
    auto = PostgresAutoStore(auto_db)
    rules = PostgresRuleStore(auto_db)
    classes = PostgresEventStore(auto_db)
    rule = await rules.save_rule(
        ME,
        StopRule(uid(703), SCOPE, "R1", {"op": "no_improve", "metric": "loss", "patience": 3}),
        NOW,
    )
    classification = await classes.save_rule(
        ME, ClassRule(uid(704), SCOPE, "oom", "private", "stderr"), NOW
    )
    handling = await auto.save_rule(
        ME,
        AutoRule(uid(705), SCOPE, "private", {"kind": "exp.run.error"}, ({"do": "notify"},)),
        NOW,
    )
    pending = Firing(uid(706), handling.id, uid(707), "private", "failed", ({"interrupted": True},))
    await auto.record(ME, pending, NOW)
    await auto.finish_firing(ME, replace(pending, outcome="done", actions=()))
    await rules.delete_rule(ME, rule.id)
    await classes.delete_rule(ME, classification.id)
    await auto.delete_rule(ME, handling.id)
    first = await auto.request_stop(ME, StopRequest(uid(708), SCOPE, RUN, None, "private"), NOW)
    with pytest.raises(AutoConflict):
        await auto.set_stop(ME, first.id, "delivered", 1)
    await auto.set_stop(ME, first.id, "approved", 1)
    await auto.set_stop(ME, first.id, "delivered", 2)
    second = await auto.request_stop(ME, StopRequest(uid(709), SCOPE, RUN, None, "private"), NOW)
    await auto.set_stop(ME, second.id, "rejected", 1)
    rows = await history(auto_db)
    assert not any(r.undoable for r in rows)
    assert "private" not in str(rows)
    assert [r.action for r in reversed(rows)] == [
        "research.stop_rule.write",
        "research.error_class.write",
        "research.auto_rule.write",
        "research.auto.fired",
        "research.stop_rule.delete",
        "research.error_class.delete",
        "research.auto_rule.delete",
        "research.stop.request",
        "research.stop.approve",
        "research.stop.deliver",
        "research.stop.request",
        "research.stop.reject",
    ]


async def test_reports_and_refs_audit_replay_is_idempotent(
    report_db: Database, audit: FakeClock
) -> None:
    store = PostgresReportStore(report_db, PostgresEventLog(report_db, audit), lambda: uid(710))
    with research_actor(audit, "sdk"):
        await store.save_report(ME, REPORT)
        await store.save_report(ME, REPORT)
        await store.save_report(
            ME,
            replace(REPORT, created_at=REPORT.created_at + timedelta(minutes=1)),
            replace_existing=True,
        )
        await store.set_refs(ME, SCOPE, DOC, (TABLE_REF,), NOW)
        assert await store.mark_stale(ME, SCOPE, SNAP.id, NOW)
        assert not await store.mark_stale(ME, SCOPE, SNAP.id, NOW)
    rows = await history(report_db)
    assert all(row.actor == "sdk" and not row.undoable for row in rows)
    assert [r.action for r in reversed(rows)] == [
        "research.report.create",
        "research.report.replace",
        "research.draft.refs",
        "research.snapshot.stale",
    ]
