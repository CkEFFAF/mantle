"""Memory access changes take effect before recall ranking and without a new session."""

from collections.abc import Iterator
from dataclasses import replace
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_memory_store import ALICE, ALICE_ROOT, BOB, WRITER, Stores
from test_memory_store import memory_db as memory_db
from test_memory_store import stores as stores

from mantle.core.ids import UUID7Source
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import (
    Embedding,
    InvalidMemory,
    MemoryBrowse,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryNotFound,
    Readers,
    RecallQuery,
)
from mantle.substrate.memory_writer import PostgresMemoryWriterStore

BOT, OTHER, FOREIGN = (UUID(int=n) for n in (68001, 68002, 68003))


@pytest.fixture
def roster(stores: Stores, request: pytest.FixtureRequest) -> Iterator[None]:
    bots = ((ALICE, BOT), (ALICE, OTHER), (BOB, FOREIGN))
    if isinstance(stores.memory, InMemoryMemoryStore):
        stores.memory.bots.update(bots)
        yield
        return
    db: DatabaseUrls = request.getfixturevalue("migrated_database")
    url = psycopg_url(db.admin)
    with psycopg.connect(url) as conn:
        for owner, bot in bots:
            scope = f"user:{owner}/agent:agent-{bot.int}"
            conn.execute(
                "INSERT INTO public.scopes (id,owner_kind,owner_id,kind) VALUES (%s,'user',%s,'agent')",
                (scope, owner),
            )
            conn.execute(
                """INSERT INTO public.bots(
                id,owner_kind,owner_id,slug,name,avatar_color,role,scope_id,
                permission_mode,created_at,updated_at)
                VALUES (%s,'user',%s,%s,'Test','#123456','assistant@1',%s,'{}',%s,%s)""",
                (bot, owner, f"agent-{bot.int}", scope, stores.clock.now(), stores.clock.now()),
            )
    try:
        yield
    finally:
        with psycopg.connect(url) as conn:
            conn.execute(
                "DELETE FROM public.bots WHERE id=ANY(%s::uuid[])", ([BOT, OTHER, FOREIGN],)
            )


async def test_readers_checked_on_every_access_including_revocation(
    stores: Stores, roster: None
) -> None:
    project = await stores.project()
    now = stores.clock.now()
    store = stores.memory
    key = await stores.remember(68011, project, "Cobalt calibration")
    query = RecallQuery((project,), "cobalt", bot_id=BOT, touch=False)
    only = Readers("bots", (BOT,))
    for target in (FOREIGN, UUID(int=68000)):
        with pytest.raises(MemoryNotFound):
            await store.update(
                WRITER, key, MemoryChanges(readers=Readers("bots", (BOT, target))), 1, now
            )
    item = await store.update(WRITER, key, MemoryChanges(readers=only), 1, now)
    assert item.readers == only and item.version == 2
    assert await store.get(WRITER, key, bot_id=BOT) == item
    assert await store.get(WRITER, key, bot_id=OTHER) is None
    assert await store.get(WRITER, key, bot_id=UUID(int=0)) is None
    assert [v.item for v in await store.recall(WRITER, query, now)] == [item]
    assert not await store.recall(WRITER, replace(query, bot_id=OTHER), now)
    with pytest.raises(MemoryConflict):
        await store.update(WRITER, key, MemoryChanges(reset_readers=True), 1, now)
    lock = await store.update(WRITER, key, MemoryChanges(readers=Readers("none")), 2, now)
    assert await store.get(WRITER, key) == lock
    assert not await store.get(WRITER, key, bot_id=BOT)
    assert not await store.recall(WRITER, query, now)
    assert not await store.search(WRITER, "cobalt", bot_id=BOT)
    assert not await store.list_items(WRITER, project, bot_id=BOT)
    assert not await store.browse(WRITER, MemoryBrowse(), bot_id=BOT)
    await store.update(WRITER, key, MemoryChanges(readers=Readers("all_bots")), 3, now)
    assert await store.get(WRITER, key, bot_id=OTHER)
    assert not await store.get(WRITER, key, bot_id=UUID(int=0))
    reset = await store.update(WRITER, key, MemoryChanges(reset_readers=True), 4, now)
    assert reset.readers is None
    assert await store.get(WRITER, key, bot_id=UUID(int=0)) == reset


async def test_content_changes_reclassify_and_owner_can_override(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    store = stores.memory
    key = await stores.remember(68012, project, "No medical advice", summary="家庭地​址")
    item = await store.get(WRITER, key)
    assert item is not None and item.sensitivity == "sensitive"
    assert await store.get(WRITER, key, bot_id=BOT) is None
    await store.update(WRITER, key, MemoryChanges(sensitivity="personal"), 1, now)
    edited = await store.update(WRITER, key, MemoryChanges(importance=0.95), 2, now)
    assert edited.sensitivity == "personal" and await store.get(WRITER, key, bot_id=BOT) == edited
    changed = await store.update(WRITER, key, MemoryChanges(content="My passport number"), 3, now)
    assert changed.sensitivity == "sensitive"
    assert not await store.get(WRITER, key, bot_id=BOT)
    assert (
        await store.update(WRITER, key, MemoryChanges(content="text", summary="public"), 4, now)
    ).sensitivity == "sensitive"
    with pytest.raises(InvalidMemory):
        await store.update(WRITER, key, MemoryChanges(kind="knowledge"), 5, now)
    with pytest.raises(InvalidMemory):
        await store.remember(
            WRITER, MemoryDraft(UUID(int=68013), project, "knowledge", "forged"), now
        )


async def test_denied_rows_cannot_displace_permitted_hits_or_get_touched(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    store = stores.memory
    target = Embedding("test", (1.0, 0.0))
    allowed = await stores.remember(68999, project, "Cobalt")
    await store.store_embedding(WRITER, allowed, Embedding("test", (0.8, 0.2)), now)
    hidden = []
    for n in range(51):
        key = await stores.remember(68100 + n, project, "Cobalt passport")
        hidden.append(key)
        await store.store_embedding(WRITER, key, target, now)
    for word, vector in (("Cobalt", None), ("unrelated", target)):
        hits = await store.recall(
            WRITER, RecallQuery((project,), word, embedding=vector, bot_id=BOT), now
        )
        assert [h.item.id for h in hits] == [allowed]
    assert [x.id for x in await store.list_items(WRITER, project, bot_id=BOT, limit=1)] == [allowed]
    assert [x.id for x in await store.browse(WRITER, MemoryBrowse(limit=1), bot_id=BOT)] == [
        allowed
    ]
    assert [x.id for x in await store.search(WRITER, "Cobalt", bot_id=BOT, limit=1)] == [allowed]
    unchanged = await store.get(WRITER, hidden[0])
    assert unchanged is not None and unchanged.use_count == 0 and unchanged.last_used_at is None


async def test_browse_intersects_roots_before_paging_without_prefix_collisions(
    stores: Stores,
) -> None:
    project = await stores.project("paper")
    sibling = await stores.project("papers")
    other = await stores.project("method")
    child = await stores.scopes.create(WRITER, project, "task", "review", None, stores.clock.now())
    first = await stores.remember(68201, project, "First")
    second = await stores.remember(68202, child.id, "Second")
    third = await stores.remember(68203, other, "Third")
    await stores.remember(68204, sibling, "Another workspace")
    await stores.remember(68205, ALICE_ROOT, "Private")
    query = MemoryBrowse(roots=(project, other))
    assert [r.id for r in await stores.memory.browse(WRITER, query)] == [third, second, first]
    assert [r.id for r in await stores.memory.browse(WRITER, replace(query, limit=1))] == [third]
    assert [r.id for r in await stores.memory.browse(WRITER, replace(query, scope=project))] == [
        first
    ]
    assert not await stores.memory.browse(WRITER, MemoryBrowse(roots=()))
    assert not await stores.memory.browse(WRITER, MemoryBrowse(roots=(f"user:{BOB}",)))


@pytest.mark.integration
async def test_content_undo_cannot_restore_a_revoked_reader(memory_db: Database) -> None:
    from mantle.core.clock import SystemClock
    from mantle.core.fakes import FakeClock
    from mantle.substrate.memory import PostgresMemoryStore
    from mantle.substrate.scopes import PostgresScopeStore

    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(memory_db, clock)
    ids = UUID7Source(clock)
    memory = PostgresMemoryStore(memory_db, events, ids=ids)
    writer = PostgresMemoryWriterStore(memory_db, events, ids)
    scope = await PostgresScopeStore(memory_db, events).create(
        WRITER, ALICE_ROOT, "project", "perm", "Permissions", clock.now()
    )
    key = ids()
    await memory.remember(WRITER, MemoryDraft(key, scope.id, "fact", "Cobalt"), clock.now())
    await memory.update(WRITER, key, MemoryChanges(readers=Readers("none")), 1, clock.now())
    (line,) = await writer.lineage(WRITER, key, limit=1)
    assert await writer.undo(WRITER, line.id, clock.now()) == "conflict"
    assert not await memory.get(WRITER, key, bot_id=BOT)


@pytest.mark.integration
def test_0085_backfills_all_owners_and_downgrades_without_reactivating_knowledge(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0084")
        with psycopg.connect(db.admin) as conn:
            # Exercise an installation where maintenance was restricted after bootstrap.
            conn.execute("REVOKE SELECT,UPDATE ON public.memory_items FROM mantle_maintenance")
            for owner in (ALICE, BOB):
                scope = f"user:{owner}"
                conn.execute(
                    "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) VALUES(%s,'user',%s,'user')",
                    (scope, owner),
                )
                conn.execute(
                    """INSERT INTO public.memory_items(id,owner_kind,owner_id,scope_id,kind,content,summary,created_at,updated_at)
                    VALUES (%s,'user',%s,%s,'fact',%s,%s,now(),now())""",
                    (
                        owner,
                        owner,
                        scope,
                        "PassPort" if owner == ALICE else "summary",
                        None if owner == ALICE else "身份证号",
                    ),
                )
        command.upgrade(config, "0085")
        with psycopg.connect(db.admin) as conn:
            assert (
                conn.execute(
                    "SELECT sensitivity,readers,version FROM public.memory_items WHERE id=ANY(%s::uuid[])",
                    ([ALICE, BOB],),
                ).fetchall()
                == [("sensitive", None, 1)] * 2
            )
            assert conn.execute(
                "SELECT has_column_privilege('mantle_maintenance','public.memory_items','content','SELECT')"
            ).fetchone() == (False,)
            for readers in (
                "{}",
                '{"mode":"bots","bot_ids":[]}',
                '{"mode":"bots","bot_ids":[null]}',
                '{"mode":"bots","bot_ids":["bad"]}',
            ):
                with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                    conn.execute(
                        "UPDATE public.memory_items SET readers=%s::jsonb WHERE id=%s",
                        (readers, ALICE),
                    )
            conn.execute("UPDATE public.memory_items SET kind='knowledge' WHERE id=%s", (ALICE,))
        command.downgrade(config, "0084")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(
                "SELECT kind,status FROM public.memory_items WHERE scope_id=%s", (ALICE_ROOT,)
            ).fetchone() == ("fact", "archived")
        command.upgrade(config, "0085")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(
                "SELECT sensitivity,status FROM public.memory_items WHERE id=%s", (ALICE,)
            ).fetchone() == ("sensitive", "archived")
