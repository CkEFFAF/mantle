from datetime import timedelta
from uuid import UUID

import pytest
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_nightly import nightly_db as nightly_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.context_protocol import ContextTrace, ContextTraceItem
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_audit import PostgresMemoryAudit
from mantle.substrate.memory_protocol import MemoryDraft
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft


@pytest.mark.integration
async def test_memory_audit_reads_own_events_and_run_evidence_only(nightly_db: Database) -> None:
    group_db = nightly_db
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    ctx = TenantContext(OWNER)
    stranger = TenantContext(STRANGER)
    scope = f"user:{OWNER}"
    ledger = PostgresMemoryAudit(group_db)
    events = PostgresEventLog(group_db, clock)
    await PostgresScopeStore(group_db, events).roots(ctx, now)
    memories = PostgresMemoryStore(group_db, events)
    tasks = PostgresTaskStore(group_db, events)
    traces = PostgresContextTraceStore(group_db)
    memory_id, bot_id, task_id, run_id = (UUID(int=55380 + i) for i in range(4))
    await memories.remember(
        ctx, MemoryDraft(memory_id, scope, "fact", "private test sentence"), now
    )
    await PostgresBotStore(group_db, events).create(
        ctx, BotDraft(bot_id, "audit-echo", "Audit echo", "#345678", sample_template()), now
    )
    await tasks.create(
        ctx, TaskDraft(task_id, bot_id, "Audit test", {"kind": "user", "id": str(OWNER)}), now
    )
    run = await tasks.start_next(ctx, bot_id, run_id, now, user_limit=10)
    assert run is not None
    trace = ContextTrace(
        run_id, (ContextTraceItem(memory_id, "fact", "recalled", 4),), "a" * 64, 4, now
    )
    assert await traces.save(ctx, run, trace)
    await traces.mark_used(ctx, run, frozenset({memory_id}), now)

    await events.append(
        ctx,
        EventDraft(
            Owner.user(OWNER),
            EventActor("user", OWNER, "session"),
            "memory.read",
            {"memory_id": str(memory_id), "outcome": "allowed", "count": 1},
            scope,
        ),
    )
    await events.append(
        stranger,
        EventDraft(
            Owner.user(STRANGER),
            EventActor("user", STRANGER, "pat"),
            "access.denied",
            {"operation": "memory.recall", "reason": "approval_required"},
        ),
    )
    (first,), summary = await ledger.page(ctx, now, None, 1)
    assert summary is not None and summary.direct_reads >= 1 and summary.recalled >= 1
    rest, next_summary = await ledger.page(ctx, now, (first.occurred_at, first.id), 40)
    assert next_summary is None
    rows = [first, *rest]
    assert {row.action for row in rows if row.memory_id == memory_id} == {
        "created",
        "read",
        "recalled",
        "used",
    }
    assert len(set(row.id for row in rows)) == len(rows)
    assert all(row.actor_id != STRANGER for row in rows)
    assert "private test sentence" not in str(rows)
    assert any(row.actor_id == bot_id and row.run_id == run_id for row in rows)
    denied_rows, denied_summary = await ledger.page(stranger, now, None, 40, audit_filter="denied")
    assert denied_summary is not None and denied_summary.attention >= 1
    assert any(row.outcome == "approval_required" and row.actor_via == "pat" for row in denied_rows)
    assert all(row.memory_id != memory_id and row.run_id != run_id for row in denied_rows)
    missing_rows, missing_summary = await ledger.page(
        ctx, now, None, 40, scope_id=f"{scope}/project:another"
    )
    assert not missing_rows and missing_summary is not None and missing_summary.recalled == 0
    later = now + timedelta(days=181)
    short_window, _ = await ledger.page(ctx, later, None, 40, retention_days=180)
    long_window, _ = await ledger.page(ctx, later, None, 40, retention_days=365)
    assert not any(row.memory_id == memory_id for row in short_window)
    assert {row.action for row in long_window if row.memory_id == memory_id} == {"created", "read"}
