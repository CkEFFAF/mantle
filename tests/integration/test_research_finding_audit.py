"""Transactional research action log and concurrent undo (m32 §5.2)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from itertools import count

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes
from research_fixtures import ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing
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
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_protocol import Board
from mantle.substrate.research_finding_undo import undo_finding
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import Baseline, Claim, Finding, FindingNotFound
from mantle.substrate.research_findings_protocol import TestEval as Evaluation

pytestmark = pytest.mark.integration
FIND = Finding(uid(410), SCOPE, "F-01", "problem", "sensitive title")
CLAIM = Claim(
    uid(411), SCOPE, "C-01", "record", "paper", "", "sensitive claim", note="sensitive note"
)
BASE = Baseline(
    uid(412),
    SCOPE,
    "B-01",
    "sensitive method",
    "reported",
    "fold",
    "val",
    citation="sensitive citation",
)


@dataclass
class History:
    db: Database
    clock: FakeClock
    events: PostgresEventLog
    store: PostgresFindingStore
    actions: PostgresActionStore

    async def rows(self) -> list[Action]:
        return await self.actions.page(ME, scope=SCOPE, actor=None, before=None, limit=30)

    async def undo(self, row: Action) -> None:
        await self.actions.undo(ME, row.id, self.clock.now(), self.apply)

    async def apply(self, row: Action, inverse: JsonObject, work: UnitOfWork) -> None:
        await undo_finding(self.db, ME, row, inverse, work, self.clock)


@pytest.fixture
async def history(research_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[History]:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(research_db, clock)
    ids = count(450)
    research_db.action_ids = lambda: uid(next(ids))
    research_db.action_keys = KeyRing(SecretBytes(b"r" * 32), {})
    try:
        yield History(
            research_db,
            clock,
            events,
            PostgresFindingStore(research_db, events),
            PostgresActionStore(research_db),
        )
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.action_log WHERE owner_id=%s", (ME.user_id,))
            conn.execute("DELETE FROM public.research_boards WHERE owner_id=%s", (ME.user_id,))


async def test_finding_status_can_only_be_undone_once_and_not_over_later_writes(
    history: History,
) -> None:
    store = history.store
    with research_actor(history.clock, "bot", uid(434)):
        first = await store.save_finding(ME, FIND, NOW)
        changed = await store.save_finding(ME, replace(first, status="resolved"), NOW, expected=1)
    row, created = await history.rows()
    assert not created.undoable and row.action == "research.finding.status"
    assert (row.actor, row.actor_id, row.before_version, row.after_version) == (
        "bot",
        uid(434),
        1,
        2,
    )
    with pytest.raises(ActionMissing):
        await history.actions.undo(THEM, row.id, NOW, history.apply)
    results = await asyncio.gather(history.undo(row), history.undo(row), return_exceptions=True)
    assert results.count(None) == 1 and sum(isinstance(r, ActionUnavailable) for r in results) == 1
    reset = await store.get_finding(ME, first.id)
    assert reset.status == "open" and reset.version == 3
    assert len(await history.events.list(ME, scope_id=SCOPE)) == 3
    with research_actor(history.clock, "user"):
        another = await store.save_finding(ME, changed, NOW, expected=3)
        await store.save_finding(
            ME, replace(another, title="Changed", status="verified"), NOW, expected=4
        )
    newest, older, *_ = await history.rows()
    assert not newest.undoable
    with pytest.raises(ActionConflict):
        await history.undo(older)
    assert (await store.get_finding(ME, first.id)).status == "verified"
    assert (await history.rows())[1].undone_at is None


async def test_claim_note_is_encrypted_and_no_key_is_irreversible(history: History) -> None:
    with research_actor(history.clock, "sdk"):
        await history.store.save_claim(ME, CLAIM, NOW)
        await history.store.save_claim(
            ME, replace(CLAIM, status="consistent", note="updated"), NOW, expected=1
        )
    row, created = await history.rows()
    assert row.action == "research.claim.check" and row.undoable and not created.undoable
    async with history.db.tenant_transaction(ME) as conn:
        record = await conn.fetchval(
            "SELECT to_jsonb(a)::text FROM public.action_log a WHERE owner_id=$1 AND id=$2",
            ME.user_id,
            row.id,
        )
    assert "sensitive note" not in record and "sensitive claim" not in record and "sealed" in record
    await history.undo(row)
    restored = await history.store.get_claim(ME, CLAIM.id)
    assert (restored.status, restored.note, restored.version) == ("unverified", CLAIM.note, 3)
    events = await history.events.list(ME, scope_id=SCOPE)
    assert len(events) == 3 and all(
        e.type == "research.claim.changed" and e.payload == {"id": str(CLAIM.id)} for e in events
    )
    history.db.action_keys = None
    with research_actor(history.clock, "user"):
        await history.store.save_claim(ME, replace(restored, status="partial"), NOW, expected=3)
    assert not (await history.rows())[0].undoable


async def test_baseline_undo_refuses_direct_and_symbolic_board_references(history: History) -> None:
    with research_actor(history.clock, "user"):
        await history.store.save_baseline(ME, BASE, NOW)
    (row,) = await history.rows()
    boards = PostgresBoardStore(history.db)
    board = Board(uid(430), SCOPE, "Draft", {"widgets": []}, BASE.id)
    await boards.save_board(ME, board, NOW)
    with pytest.raises(ActionUnavailable):
        await history.undo(row)
    await boards.save_board(
        ME,
        replace(
            board, baseline_id=None, definition={"widgets": [{"rows": [{"baseline": "B-01"}]}]}
        ),
        NOW,
        expected=1,
    )
    with pytest.raises(ActionUnavailable):
        await history.undo(row)
    assert (await history.rows())[0].undone_at is None
    await boards.save_board(ME, replace(board, baseline_id=None), NOW, expected=2)
    await history.undo(row)
    with pytest.raises(FindingNotFound):
        await history.store.get_baseline(ME, BASE.id)
    assert len(await history.events.list(ME, scope_id=SCOPE)) == 2


async def test_locked_evaluation_writes_never_have_an_inverse(history: History) -> None:
    with research_actor(history.clock, "sdk"):
        store = history.store
        trial = await store.request_test_eval(
            ME, Evaluation(uid(440), VARIANT, RUN, {"rule": "last"}), NOW
        )
        yes = await store.save_test_eval(
            ME, replace(trial, state="approved", decided_at=NOW), expected=1
        )
        await store.save_test_eval(
            ME, replace(yes, state="done", metrics={"accuracy": 0.7}, executed_at=NOW), expected=2
        )
        new = replace(trial, id=uid(441), supersede_reason="private")
        await store.request_test_eval(ME, new, NOW, supersede=trial.id)
        await store.save_test_eval(ME, replace(new, state="rejected", decided_at=NOW), expected=1)
    rows = await history.rows()
    assert [a.action for a in reversed(rows)] == [
        "research.test_eval." + name
        for name in ("request", "approve", "complete", "supersede", "request", "reject")
    ]
    assert not any(row.undoable for row in rows)
    with pytest.raises(ActionUnavailable):
        await history.undo(rows[0])
