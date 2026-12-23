"""R-11: atomic queue and run undo with owner, state and revision checks."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from itertools import count

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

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
from mantle.substrate.research_job_undo import undo_job
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import Queue, QueueChanged, QueueItem
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

pytestmark = pytest.mark.integration
A = QueueItem(
    uid(403), SCOPE, VARIANT, "private command", "/private", env={"HP_LR": "private option"}
)
B = replace(A, id=uid(404))


@pytest.fixture
async def db(research_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    counter = count(410)
    research_db.action_ids = lambda: uid(next(counter))
    try:
        with research_actor(FakeClock(SystemClock().now()), "user"):
            yield research_db
    finally:
        research_db.action_ids = None
        research_db.action_keys = None
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.action_log WHERE owner_id=%s", (ME.user_id,))


async def _history(db: Database, ctx: TenantContext = ME) -> list[Action]:
    return await PostgresActionStore(db).page(ctx, scope=SCOPE, actor=None, before=None, limit=30)


async def _undo(db: Database, row: Action, ctx: TenantContext = ME, *, fail: bool = False) -> None:
    clock = FakeClock(SystemClock().now())

    async def apply(entry: Action, inverse: JsonObject, unit: UnitOfWork) -> None:
        await undo_job(db, ctx, entry, inverse, unit, clock)
        if fail:
            raise RuntimeError("failed final audit")

    await PostgresActionStore(db).undo(ctx, row.id, clock.now(), apply)


async def test_submit_retracts_only_unclaimed_item_once_and_never_logs_commands(
    db: Database,
) -> None:
    queue = PostgresQueueStore(db)
    await queue.submit(ME, A, NOW)
    [submission] = await _history(db)
    assert submission.action == "research.queue.submit" and submission.undoable
    assert await _history(db, THEM) == []
    with pytest.raises(ActionMissing):
        await _undo(db, submission, THEM)
    with pytest.raises(RuntimeError, match="failed final audit"):
        await _undo(db, submission, fail=True)
    assert (await queue.get_item(ME, A.id)).state == "queued"
    assert (await queue.queue(ME, SCOPE)).revision == 1
    results = await asyncio.gather(
        *(_undo(db, submission) for _ in range(3)), return_exceptions=True
    )
    assert results.count(None) == 1 and sum(isinstance(e, ActionUnavailable) for e in results) == 2
    assert (await queue.queue(ME, SCOPE)).revision == 2
    assert (await queue.get_item(ME, A.id)).state == "cancelled"
    async with db.tenant_transaction(ME) as conn:
        assert "private" not in str(
            await conn.fetch("SELECT * FROM public.action_log WHERE owner_id=$1", ME.user_id)
        )
    events = PostgresEventLog(db, FakeClock(SystemClock().now()))
    assert [(e.type, e.payload) for e in await events.list(ME, scope_id=SCOPE)] == [
        ("research.queue.changed", {"revision": 2})
    ]


async def test_reorder_restores_all_ranks_but_rejects_in_place_modification(db: Database) -> None:
    queue = PostgresQueueStore(db)
    rev = await queue.reorder(ME, SCOPE, 0, [])
    assert await _history(db) == []
    await queue.submit(ME, A, NOW)
    await queue.submit(ME, B, NOW)
    bot = uid(493)
    with research_actor(FakeClock(SystemClock().now()), "bot", bot):
        rev = await queue.reorder(ME, SCOPE, rev + 2, [B.id, A.id])
    [row] = await PostgresActionStore(db).page(ME, scope=SCOPE, actor="bot", before=None, limit=20)
    assert row.action == "research.queue.reorder" and row.actor_id == bot
    assert [i.id for i in await queue.items(ME, SCOPE)] == [B.id, A.id]
    await _undo(db, row)
    assert [(i.id, i.rank) for i in await queue.items(ME, SCOPE)] == [(A.id, 0), (B.id, 1)]
    with pytest.raises(ActionUnavailable):
        await _undo(db, row)
    rev = await queue.reorder(ME, SCOPE, rev + 1, [B.id, A.id])
    [latest] = [
        a for a in await _history(db) if a.action == "research.queue.reorder" and a.actor == "user"
    ]
    await queue.transition(ME, B.id, ("queued",), "queued", NOW, resources={"gpus": 2})
    assert (await queue.queue(ME, SCOPE)).revision == rev
    with pytest.raises(ActionUnavailable):
        await _undo(db, latest)
    assert [i.id for i in await queue.items(ME, SCOPE)] == [B.id, A.id]


async def test_queue_revision_and_dispatch_fence_prevent_stale_undo(db: Database) -> None:
    queue = PostgresQueueStore(db)
    await queue.set_queue(ME, Queue(SCOPE, backfill=True))
    await queue.hold(ME, SCOPE, False)
    _, revision = await queue.submit(ME, A, NOW)
    await queue.reorder(ME, SCOPE, revision, [A.id])
    await queue.transition(
        ME, A.id, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
    )
    actions = await _history(db)
    assert len(actions) == 5
    for row in actions:
        if row.action in ("research.queue.submit", "research.queue.reorder"):
            with pytest.raises(ActionConflict):
                await _undo(db, row)
        else:
            assert not row.undoable
            with pytest.raises(ActionUnavailable):
                await _undo(db, row)
    assert (await queue.get_item(ME, A.id)).state == "dispatching"


async def test_outcome_restores_only_metadata_and_detects_same_clock_write(db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(db, clock)
    runs = PostgresRunInfoStore(db, events)
    original = await runs.save(ME, RunInfo(RUN, VARIANT, snapshot={"seed": 3}), NOW)
    marked = await runs.save(
        ME, replace(original, outcome="poor", outcome_note="private note"), NOW
    )
    [row] = [a for a in await _history(db) if a.action == "research.run.outcome"]
    assert row.undoable
    with pytest.raises(ActionMissing):
        await _undo(db, row, THEM)
    await _undo(db, row)
    restored = await runs.get(ME, RUN)
    assert replace(restored, updated_at=NOW) == original
    assert [(e.type, e.payload) for e in await events.list(ME, scope_id=SCOPE)] == [
        ("research.run.changed", {"id": str(RUN)}),
    ]
    await runs.save(ME, marked, NOW)
    [latest] = [
        a for a in await _history(db) if a.action == "research.run.outcome" and not a.undone_at
    ]
    await runs.save(ME, replace(marked, snapshot={"seed": 4}), NOW)
    with pytest.raises(ActionConflict):
        await _undo(db, latest)
    assert (await runs.get(ME, RUN)).outcome == "poor"
    stopped = await runs.save(ME, replace(marked, end_reason="stopped_by_user"), LATER)
    [stop] = [a for a in await _history(db) if a.action == "research.run.stop"]
    assert not stop.undoable
    with pytest.raises(ActionUnavailable):
        await _undo(db, stop)
    assert await runs.get(ME, RUN) == stopped


@pytest.mark.parametrize("has_key", [False, True])
async def test_prior_note_is_never_plaintext_in_activity(db: Database, has_key: bool) -> None:
    if has_key:
        db.action_keys = KeyRing(SecretBytes(b"x" * 32), {})
    runs = PostgresRunInfoStore(db)
    old = await runs.save(
        ME, RunInfo(RUN, VARIANT, outcome="poor", outcome_note="private text"), NOW
    )
    await runs.save(ME, replace(old, outcome="invalid", outcome_note="new text"), LATER)
    [row] = [a for a in await _history(db) if a.action == "research.run.outcome"]
    assert row.undoable is has_key
    async with db.tenant_transaction(ME) as conn:
        raw = await conn.fetchval(
            "SELECT undo FROM public.action_log WHERE owner_id=$1 AND id=$2", ME.user_id, row.id
        )
    assert "private text" not in str(raw) and "new text" not in str(raw)
    if has_key:
        await _undo(db, row)
        assert (await runs.get(ME, RUN)).outcome_note == old.outcome_note
    else:
        with pytest.raises(ActionUnavailable):
            await _undo(db, row)


async def test_worker_claim_and_submission_retraction_only_one_can_win(db: Database) -> None:
    queue = PostgresQueueStore(db)
    await queue.submit(ME, A, NOW)
    [entry] = await _history(db)
    claim, retract = await asyncio.gather(
        queue.transition(
            ME, A.id, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
        ),
        _undo(db, entry),
        return_exceptions=True,
    )
    item = await queue.get_item(ME, A.id)
    if item.state == "dispatching":
        assert item == claim and isinstance(retract, ActionConflict)
    else:
        assert item.state == "cancelled" and item.device_id is None
        assert isinstance(claim, QueueChanged) and retract is None
    assert (await queue.queue(ME, SCOPE)).revision == 2


async def test_legacy_sdk_mark_is_private_to_its_owner(db: Database) -> None:
    runs = PostgresRunInfoStore(db)
    with research_actor(FakeClock(SystemClock().now()), "sdk"):
        await runs.save(ME, RunInfo(RUN, outcome="invalid"), NOW)
    assert await _history(db) == []
    [entry] = await PostgresActionStore(db).page(
        ME, scope=f"user:{ME.user_id}", actor="sdk", before=None, limit=20
    )
    assert entry.actor_id == ME.user_id
    await _undo(db, entry)
    assert (await runs.get(ME, RUN)).outcome is None
