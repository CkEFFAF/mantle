"""Archive and board inverses, reversal audit rows and failed transactions."""

from collections.abc import AsyncIterator
from dataclasses import replace
from itertools import count

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes
from research_fixtures import IDEA, ME, NOW, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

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
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_protocol import Board
from mantle.substrate.research_protocol import Link, Variant
from mantle.substrate.research_undo import undo_research

pytestmark = pytest.mark.integration


@pytest.fixture
async def db(research_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    ids = count(902)
    research_db.action_ids = lambda: uid(next(ids))
    research_db.action_keys = KeyRing(SecretBytes(b"v" * 32), {})
    try:
        with research_actor(FakeClock(NOW), "sdk"):
            yield research_db
    finally:
        research_db.action_ids = None
        research_db.action_keys = None
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.research_boards WHERE owner_id=%s", (ME.user_id,))
            conn.execute("DELETE FROM public.action_log WHERE owner_id=%s", (ME.user_id,))


async def page(db: Database, scope: str = SCOPE) -> list[Action]:
    return await PostgresActionStore(db).page(
        ME, scope=scope, actor=None, before=None, limit=20, research_only=True
    )


async def reverse(db: Database, action: Action, ctx: TenantContext = ME) -> None:
    async def apply(entry: Action, data: JsonObject, work: UnitOfWork) -> None:
        await undo_research(db, ctx, entry, data, work, FakeClock(NOW))

    await PostgresActionStore(db).undo(ctx, action.id, NOW, apply)


async def test_retire_child_only_once_without_losing_lineage(db: Database) -> None:
    archive = PostgresResearchStore(db)
    child = await archive.save_variant(
        ME, Variant(uid(830), IDEA, "v2", "Test", parent_id=VARIANT), NOW
    )
    (row,) = await page(db)
    assert row.actor == "sdk" and row.actor_id == ME.user_id and row.undoable
    assert await page(db, SCOPE + "/task:other") == []
    with pytest.raises(ActionMissing):
        await reverse(db, row, THEM)
    await reverse(db, row)
    current = await archive.get_variant(ME, child.id)
    assert current.status == "abandoned" and current.parent_id == VARIANT and current.version == 2
    with pytest.raises(ActionUnavailable):
        await reverse(db, row)
    undo, original = await page(db)
    assert undo.action == "research.undo" and undo.target_id == original.id and not undo.undoable
    assert original.undone_at == NOW


async def test_private_data_sealed_and_conflict_keeps_newer_edits(db: Database) -> None:
    archive = PostgresResearchStore(db)
    original = await archive.get_idea(ME, IDEA)
    before = await archive.save_idea(
        ME, replace(original, origin="private text"), NOW, expected=original.version
    )
    saved = await archive.save_idea(
        ME, replace(before, title="Latest"), NOW, expected=before.version
    )
    second, first = await page(db)
    async with db.tenant_transaction(ME) as conn:
        payload = await conn.fetchval(
            "SELECT undo FROM public.action_log WHERE owner_id=$1 AND id=$2", ME.user_id, second.id
        )
        assert "sealed" in payload and "private text" not in str(payload)
    with pytest.raises(ActionConflict):
        await reverse(db, first)
    assert (await archive.get_idea(ME, IDEA)) == saved
    await reverse(db, second)
    final = await archive.get_idea(ME, IDEA)
    assert final.origin == "private text" and final.title == original.title
    assert final.version == saved.version + 1
    assert (await page(db))[-1].undone_at is None


async def test_board_and_variant_restore_preserve_versions(db: Database) -> None:
    boards = PostgresBoardStore(db)
    board = await boards.save_board(ME, Board(uid(840), SCOPE, "Prior", {"widgets": []}), NOW)
    await boards.save_board(ME, replace(board, name="Next"), NOW, expected=board.version)
    await reverse(db, (await page(db))[0])
    latest = await boards.get_board(ME, board.id)
    assert (latest.name, latest.version, latest.revision) == ("Prior", 3, 3)
    archive = PostgresResearchStore(db)
    v = await archive.get_variant(ME, VARIANT)
    await archive.save_variant(ME, replace(v, config={"batch": 2}), NOW, expected=v.version)
    await reverse(db, (await page(db))[0])
    assert (await archive.get_variant(ME, v.id)).config == v.config


async def test_manual_link_undo_and_no_key_fails_closed(db: Database) -> None:
    archive = PostgresResearchStore(db)
    await archive.add_link(ME, Link(uid(860), "variant", VARIANT, "idea", "mentions", IDEA), NOW)
    (row,) = await page(db, f"user:{ME.user_id}")
    await reverse(db, row)
    assert not await archive.links(ME, src_id=VARIANT)
    db.action_keys = None
    idea = await archive.get_idea(ME, IDEA)
    await archive.save_idea(ME, replace(idea, title="Revised"), NOW, expected=idea.version)
    (change,) = await page(db)
    assert not change.undoable
    with pytest.raises(ActionUnavailable):
        await reverse(db, change)


async def test_a_record_goes_back_to_what_it_said(db: Database) -> None:
    from mantle.substrate.research_records import PostgresExpRecordStore
    from mantle.substrate.research_records_protocol import ExpRecord

    async with db.tenant_transaction(ME) as conn:
        await conn.execute(
            "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) "
            "VALUES($1,'user',$2,'project') ON CONFLICT DO NOTHING",
            SCOPE,
            ME.user_id,
        )
    records = PostgresExpRecordStore(db)
    first = ExpRecord(SCOPE, "variant", VARIANT, notes={"analysis": "用户写的"})
    saved = await records.save(ME, first, NOW)
    await records.save(ME, replace(saved, notes={"analysis": "Bot 写的"}), NOW, expected=1)
    [newest, oldest] = [a for a in await page(db) if a.action == "research.record.update"]
    assert (newest.before_version, newest.after_version, newest.undoable) == (1, 2, True)
    with pytest.raises(ActionConflict):
        await reverse(db, oldest)
    await reverse(db, newest)
    now = await records.get(ME, SCOPE, "variant", VARIANT)
    assert now and now.notes == {"analysis": "用户写的"} and now.version == 3
