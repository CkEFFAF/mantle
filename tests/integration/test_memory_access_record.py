"""W-08: validate the actual store hooks, including failure inside PostgreSQL."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from test_group_store import group_db as group_db
from test_memory_grants_store import ROOT, RUN, A, postgres
from test_memory_grants_store import consent_db as consent_db
from test_memory_spaces_store import GROUP, SOURCE, Shared, draft
from test_memory_spaces_store import shared as shared
from test_workspace_store import ME, NOW, ONE, uid
from test_workspace_store import workspace_db as workspace_db

from mantle.core.fakes import FakeClock
from mantle.substrate import memory_access_record
from mantle.substrate.context_protocol import ContextSearch
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.database import Connection, Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import AccessEntry, AccessFilter
from mantle.substrate.memory_access_record import AccessLogUnavailable
from mantle.substrate.memory_protocol import MemoryChanges, MemoryDraft, RecallQuery

pytestmark = pytest.mark.integration


async def _fail_insert(conn: Connection, entry: AccessEntry) -> None:
    # A real statement error leaves the transaction aborted until rollback.
    await conn.execute("SELECT 1 / 0")


async def test_required_append_failure_rolls_back_consent_and_blocks_sensitive_reads(
    consent_db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grants = postgres(consent_db)
    store = PostgresMemoryStore(consent_db, PostgresEventLog(consent_db, FakeClock(NOW)))
    assert await grants.request(ME, ONE, RUN, (A,), NOW)
    with monkeypatch.context() as patch:
        patch.setattr(memory_access_record, "append_access_entry", _fail_insert)
        with pytest.raises(AccessLogUnavailable):
            await grants.decide(ME, A, ONE, "once", NOW, run_id=RUN)
        (grant,) = await grants.grants(ME, NOW)
        assert grant.state == "pending"
        assert await store.get(ME, A, bot_id=ONE, run_id=RUN) is None
    await grants.decide(ME, A, ONE, "once", NOW, run_id=RUN)
    query = RecallQuery((ROOT,), "anemone", bot_id=ONE, run_id=RUN)
    source = PostgresContextSource(consent_db)
    search = ContextSearch((ROOT,), query.text, NOW, bot_id=ONE, run_id=RUN)
    with monkeypatch.context() as patch:
        patch.setattr(memory_access_record, "append_access_entry", _fail_insert)
        with pytest.raises(AccessLogUnavailable):
            await store.get(ME, A)
        with pytest.raises(AccessLogUnavailable):
            await store.recall(ME, query, NOW)
        with pytest.raises(AccessLogUnavailable):
            await source.candidates(ME, search)
        with pytest.raises(AccessLogUnavailable):
            await source.visible_pieces(
                ME, (A,), (), NOW, include_archived=False, bot_id=ONE, run_id=RUN
            )
        with pytest.raises(AccessLogUnavailable):
            await store.retract(ME, A, NOW)
    assert [piece.id for piece in await source.candidates(ME, search)] == [A]
    assert [hit.item.id for hit in await store.recall(ME, query, NOW)] == [A]
    ledger = PostgresMemoryAccessLog(consent_db)
    rows = await ledger.page(ME, AccessFilter(memory_id=A))
    assert {(row.op, row.decision) for row in rows} == {
        ("write", "allow"),
        ("reveal_sensitive", "ask"),
        ("approve", "approved_once"),
        ("recall", "allow"),
    }
    recalls = [row for row in rows if row.op == "recall"]
    assert len(recalls) == 2
    assert {row.reason for row in recalls} == {"compiler_candidates", None}
    assert all(row.actor.id == ONE and row.context and row.context.id == RUN for row in recalls)
    assert query.text not in repr(rows)


async def test_only_ordinary_recall_can_recover_from_a_failed_append(
    consent_db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    memory_id = uid(8910)
    store = PostgresMemoryStore(consent_db, PostgresEventLog(consent_db, FakeClock(NOW)))
    await store.remember(ME, MemoryDraft(memory_id, ROOT, "fact", "anemone ordinary"), NOW)
    failure = Mock()
    consent_db.audit_failure = failure
    query = RecallQuery((ROOT,), "ordinary", bot_id=ONE, run_id=RUN)
    with monkeypatch.context() as patch:
        patch.setattr(memory_access_record, "append_access_entry", _fail_insert)
        assert [hit.item.id for hit in await store.recall(ME, query, NOW)] == [memory_id]
        failure.assert_called_once_with()
        assert "anemone" not in caplog.text and "division by zero" not in caplog.text
    item = await store.get(ME, memory_id)
    assert item is not None and item.use_count == 1
    await store.update(ME, memory_id, MemoryChanges(content="revised"), 1, NOW)
    await store.retract(ME, memory_id, NOW)
    ledger = PostgresMemoryAccessLog(consent_db)
    rows = await ledger.page(ME, AccessFilter(memory_id=memory_id))
    assert {row.op for row in rows} == {"write", "read", "edit", "forget"}


async def test_shared_approval_audit_failure_rolls_back_publication_and_separates_owners(
    shared: Shared,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = await shared.store.submit(
        shared.owner,
        replace(
            draft(),
            source_memory_id=SOURCE,
            source_version=1,
        ),
        NOW,
    )
    with monkeypatch.context() as patch:
        patch.setattr(memory_access_record, "append_access_entry", _fail_insert)
        with pytest.raises(AccessLogUnavailable):
            await shared.store.decide(shared.owner, pending.id, "approve", None, NOW)
    assert [p.id for p in await shared.store.proposals(shared.owner, GROUP, "pending", NOW)] == [
        pending.id
    ]
    published = await shared.store.decide(shared.owner, pending.id, "approve", None, NOW)
    assert published.result_memory_id is not None
    assert await shared.memory.get(shared.viewer, published.result_memory_id)
    ledger = PostgresMemoryAccessLog(shared.db)
    group_filter = AccessFilter(group_id=GROUP)
    group = await ledger.page(shared.owner, group_filter)
    assert {row.op for row in group} == {"propose", "approve", "read"}
    assert all(SOURCE not in row.memory_ids for row in group)
    assert all(row.context is None for row in group)
    assert pending.text not in repr(group)
    assert [row.op for row in await ledger.page(shared.viewer, group_filter)] == ["read"]
    assert await ledger.page(shared.owner, AccessFilter(memory_id=SOURCE, op="share"))
