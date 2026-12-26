"""Run the memory contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import GLOBAL_ROOT, ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from psycopg.types.json import Jsonb

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import GLOBAL_OWNER_ID, TenantContext
from mantle.core.trust import origin
from mantle.models.embedding import (
    DIMENSIONS,
    QWEN,
    EmbeddingGateway,
    EmbeddingUnavailable,
    EmbedResult,
)
from mantle.ops.jobs import Worker
from mantle.substrate.context_protocol import ContextSearch
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import (
    EMBED_MEMORY,
    Embedding,
    InvalidMemory,
    MemoryBrowse,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryKind,
    MemoryNotFound,
    MemoryStore,
    RecallQuery,
)
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope, ScopeStore
from mantle.substrate.usage import PostgresUsageStore
from mantle.worker import register_memory_embeddings

ALICE = UUID(int=2101)
BOB = UUID(int=2102)
LAB = UUID(int=2103)
LAB_ROOT = f"group:{LAB}"
ALICE_ROOT = f"user:{ALICE}"
WRITER = TenantContext(ALICE, (LAB,), (LAB,))
READER = TenantContext(BOB, (LAB,), ())
OUTSIDER = TenantContext(UUID(int=2104))


@dataclass(slots=True)
class Stores:
    memory: MemoryStore
    scopes: ScopeStore
    events: EventLog
    clock: FakeClock

    async def project(self, slug: str = "thesis") -> str:
        scope = await self.scopes.create(
            WRITER, ALICE_ROOT, "project", slug, None, self.clock.now()
        )
        return scope.id

    async def remember(
        self, number: int, scope: str, content: str, kind: MemoryKind = "fact", **extra: object
    ) -> UUID:
        draft = MemoryDraft(UUID(int=number), scope, kind, content, **extra)  # type: ignore[arg-type]
        item = await self.memory.remember(WRITER, draft, self.clock.now())
        return item.id


@pytest.fixture
async def memory_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
            "VALUES (%s, 'group', %s, 'group')",
            (LAB_ROOT, LAB),
        )
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        owners = [ALICE, BOB, LAB, OUTSIDER.user_id]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) "
                "AND parent_id IS NOT NULL",
                (owners,),
            )
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("memory_db")
        events = PostgresEventLog(db, clock)
        return Stores(
            PostgresMemoryStore(db, events), PostgresScopeStore(db, events), events, clock
        )
    memory = InMemoryEventLog(clock)
    now = clock.now()
    lab = Scope(LAB_ROOT, Owner.group(LAB), "group", None, None, "active", {}, now, now)
    scopes = InMemoryScopeStore(memory, (lab,))
    return Stores(InMemoryMemoryStore(memory, scopes), scopes, memory, clock)


async def test_personal_browse_filters_before_paging_and_ignores_shared_rows(
    stores: Stores,
) -> None:
    project = await stores.project()
    first = await stores.remember(2161, project, "Launch is 90%_done")
    second = await stores.remember(2162, ALICE_ROOT, "Next", summary="Launch 窗口")
    await stores.remember(2163, ALICE_ROOT, "Launch reminder", "todo")
    await stores.remember(2164, LAB_ROOT, "Launch shared")
    filters = MemoryBrowse(text="laUNCH", kind="fact", limit=1)
    (row,) = await stores.memory.browse(WRITER, filters)
    assert row.id == second
    (other,) = await stores.memory.browse(WRITER, replace(filters, before=(row.updated_at, row.id)))
    assert other.id == first
    assert await stores.memory.browse(READER, filters) == []
    with pytest.raises(MemoryNotFound):
        await stores.memory.browse(OUTSIDER, MemoryBrowse(scope=project))
    with pytest.raises(MemoryNotFound):
        await stores.memory.browse(READER, MemoryBrowse(scope=LAB_ROOT))
    assert await stores.memory.browse(WRITER, MemoryBrowse(text="%_")) == [other]
    legacy = await stores.remember(2165, project, "Legacy", tier="confirmed", trust="trusted")
    await stores.remember(
        2166,
        ALICE_ROOT,
        "Legacy",
        tier="confirmed",
        trust="trusted",
        provenance=origin("user", ALICE_ROOT),
    )
    await stores.remember(
        2167,
        ALICE_ROOT,
        "Legacy",
        tier="confirmed",
        trust="trusted",
        provenance=origin("user", f"user:{BOB}"),
    )
    assert [
        item.id
        for item in await stores.memory.browse(
            WRITER, MemoryBrowse(text="Legacy", tier="confirmed")
        )
    ] == [UUID(int=2166)]
    assert [
        item.id
        for item in await stores.memory.browse(
            WRITER, MemoryBrowse(text="Legacy", tier="tentative")
        )
    ] == [UUID(int=2167), legacy]
    assert await stores.memory.browse(WRITER, MemoryBrowse(text="窗口", scope=ALICE_ROOT)) == [row]
    assert not await stores.memory.browse(
        WRITER, MemoryBrowse(since=row.created_at + timedelta(days=1))
    )
    assert [
        item.id
        for item in await stores.memory.list_items(
            WRITER, ALICE_ROOT, tier="confirmed", text="legacy"
        )
    ] == [UUID(int=2166)]
    assert await stores.memory.list_items(WRITER, project, tier="confirmed", text="legacy") == []
    stale = await stores.memory.feedback(
        WRITER, second, "stale", stores.clock.now(), expected_version=1
    )
    now = stores.clock.now()
    assert not await stores.memory.browse(WRITER, MemoryBrowse(at=now, text="窗口"))
    assert await stores.memory.browse(WRITER, MemoryBrowse(at=now, status="expired")) == [stale]
    await stores.memory.retract(WRITER, first, stores.clock.now())
    assert not await stores.memory.browse(WRITER, MemoryBrowse(scope=project, text="Launch"))
    assert (await stores.memory.browse(WRITER, MemoryBrowse(status="deleted")))[0].id == first
    with pytest.raises(InvalidMemory):
        MemoryBrowse(text="\x00")


async def test_waiting_embeddings_counts_active_personal_memories_per_model(stores: Stores) -> None:
    now = stores.clock.now()
    root = await stores.project()
    one = await stores.remember(2874, root, "temporary", valid_until=now + timedelta(minutes=1))
    await stores.remember(2875, ALICE_ROOT, "personal")
    await stores.remember(2876, LAB_ROOT, "shared")
    assert await stores.memory.waiting_embeddings(WRITER, QWEN, now) == 2
    assert await stores.memory.waiting_embeddings(READER, QWEN, now) == 0
    assert await stores.memory.waiting_embeddings(WRITER, QWEN, now + timedelta(minutes=2)) == 1
    await stores.memory.store_embedding(WRITER, one, Embedding(QWEN, (1.0, 0.0)), now)
    assert await stores.memory.waiting_embeddings(WRITER, QWEN, now) == 1
    assert await stores.memory.waiting_embeddings(WRITER, "another-model", now) == 2


async def test_active_count_only_covers_the_owners_exact_scope(stores: Stores) -> None:
    root = await stores.project()
    now = stores.clock.now()
    expiry = now + timedelta(minutes=2)
    await stores.remember(2871, root, "temporary", valid_until=expiry)
    await stores.remember(2872, root, "permanent")
    await stores.remember(2873, ALICE_ROOT, "unrelated")
    assert await stores.memory.active_count(WRITER, root, now) == 2
    assert await stores.memory.active_count(WRITER, root, expiry) == 1
    assert await stores.memory.active_count(WRITER, ALICE_ROOT, now) == 1
    with pytest.raises(MemoryNotFound):
        await stores.memory.active_count(READER, root, now)
    with pytest.raises(MemoryNotFound):
        await stores.memory.active_count(WRITER, LAB_ROOT, now)


async def test_remember_update_and_retract(stores: Stores) -> None:
    project = await stores.project()
    memory_id = await stores.remember(2110, project, "Alice prefers PyTorch over JAX")
    item = await stores.memory.get(WRITER, memory_id)
    assert item is not None and item.owner == Owner.user(ALICE) and item.version == 1
    assert await stores.memory.get(OUTSIDER, memory_id) is None
    with pytest.raises(InvalidMemory):
        await stores.remember(2111, project, " ")
    with pytest.raises(MemoryNotFound):
        await stores.memory.remember(
            OUTSIDER, MemoryDraft(UUID(int=2112), project, "fact", "x"), stores.clock.now()
        )

    later = stores.clock.now() + timedelta(minutes=1)
    changed = await stores.memory.update(
        WRITER, memory_id, MemoryChanges(content="Alice prefers JAX now", importance=0.9), 1, later
    )
    assert changed.version == 2 and changed.importance == pytest.approx(0.9)
    with pytest.raises(MemoryConflict):
        await stores.memory.update(WRITER, memory_id, MemoryChanges(summary="x"), 1, later)
    with pytest.raises(MemoryConflict):
        await stores.memory.retract(WRITER, memory_id, later, expected_version=1)
    with pytest.raises(MemoryConflict):
        await stores.memory.feedback(WRITER, memory_id, "wrong", later, expected_version=1)
    assert await stores.memory.get(WRITER, memory_id) == changed
    listed = await stores.memory.list_items(WRITER, project)
    assert [entry.id for entry in listed] == [memory_id]
    retracted = await stores.memory.retract(WRITER, memory_id, later)
    assert retracted.status == "deleted"
    assert await stores.memory.get(WRITER, memory_id) is None
    assert await stores.memory.list_items(WRITER, project) == []
    events = await stores.events.list(
        WRITER, types={"memory.created", "memory.updated", "memory.retracted"}
    )
    assert [event.type for event in events] == [
        "memory.created",
        "memory.updated",
        "memory.retracted",
    ]


async def test_an_agent_edit_cannot_keep_the_previous_trusted_label(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    human = origin("user", f"user:{ALICE}")
    agent = origin("agent", f"token:{UUID(int=2115)}")
    memory_id = await stores.remember(
        2116, project, "Initial fact", trust="trusted", provenance=human
    )
    changed = await stores.memory.update(
        WRITER,
        memory_id,
        MemoryChanges(summary="Imported summary", source=("untrusted", agent)),
        1,
        now,
    )
    assert (changed.trust, changed.provenance) == ("untrusted", agent)
    assert changed.tier == "tentative"
    feedback = await stores.memory.feedback(WRITER, memory_id, "useful", now)
    assert (feedback.trust, feedback.provenance) == ("untrusted", agent)
    (event,) = await stores.events.list(WRITER, types={"memory.updated"})
    assert (event.trust, event.provenance) == ("untrusted", agent)
    assert await stores.memory.get(OUTSIDER, memory_id) is None


async def test_a_user_can_confirm_memory_by_editing_its_content(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    source = origin("user", ALICE_ROOT)
    memory_id = await stores.remember(
        2117,
        project,
        "Prefer written updates",
        "preference",
        trust="untrusted",
        provenance=origin("file", "file:meeting"),
    )
    original = await stores.memory.get(WRITER, memory_id)
    assert original is not None and original.tier == "tentative"
    metadata = await stores.memory.update(
        WRITER,
        memory_id,
        MemoryChanges(summary="Communication", source=("trusted", source)),
        original.version,
        now,
    )
    assert metadata.tier == "tentative"
    edited = await stores.memory.update(
        WRITER,
        memory_id,
        MemoryChanges(content="Use daily written updates", source=("trusted", source)),
        metadata.version,
        now,
    )
    assert (edited.tier, edited.trust, edited.summary) == ("confirmed", "trusted", None)
    assert await stores.memory.get(WRITER, memory_id) == edited
    assert await stores.memory.get(OUTSIDER, memory_id) is None


@pytest.mark.integration
def test_legacy_memory_tiers_and_expired_rows_survive_migration(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    first, second, third, fourth = (UUID(int=96_030 + i) for i in range(4))
    ids = [first, second, third, fourth]
    # Its own database: undoing 0039 drops grants that later tests in a shared one rely on.
    with isolated_database(database_urls) as own:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", own.owner)
        url = own.admin
        command.upgrade(config, "head")
        command.downgrade(config, "0038")
        with psycopg.connect(url) as db:
            db.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                "VALUES (%s, 'user', %s, 'project')",
                (ALICE_ROOT, ALICE),
            )
            with db.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO public.memory_items "
                    "(id, owner_kind, owner_id, scope_id, kind, content, trust, provenance, created_at, updated_at) "
                    "VALUES (%s, 'user', %s, %s, 'fact', 'Calibration window', %s, %s, now(), now())",
                    [
                        (first, ALICE, ALICE_ROOT, "trusted", Jsonb(origin("user", ALICE_ROOT))),
                        (
                            second,
                            ALICE,
                            ALICE_ROOT,
                            "untrusted",
                            Jsonb(origin("provider", "model:external")),
                        ),
                        (third, ALICE, ALICE_ROOT, "trusted", Jsonb({})),
                        (
                            fourth,
                            ALICE,
                            ALICE_ROOT,
                            "internal",
                            Jsonb(origin("tool", "tool:search")),
                        ),
                    ],
                )
        command.upgrade(config, "head")
        with psycopg.connect(url) as db:
            assert db.execute(
                "SELECT id, tier, statement_at = updated_at FROM public.memory_items "
                "WHERE id = ANY(%s::uuid[]) ORDER BY id",
                (ids,),
            ).fetchall() == [
                (first, "confirmed", True),
                (second, "tentative", True),
                (third, "tentative", True),
                (fourth, "observed", True),
            ]
            db.execute("UPDATE public.memory_items SET status = 'expired' WHERE id = %s", (second,))
        command.downgrade(config, "0038")
        with psycopg.connect(url) as db:
            assert db.execute(
                "SELECT status, content FROM public.memory_items WHERE id = %s", (second,)
            ).fetchone() == ("archived", "Calibration window")
            assert db.execute(
                "SELECT 1 FROM public.memory_search_terms WHERE memory_id = %s AND term = 'calibration'",
                (second,),
            ).fetchone() == (1,)
        command.upgrade(config, "head")


async def test_group_memory_follows_group_roles(stores: Stores) -> None:
    memory_id = await stores.remember(
        2120,
        LAB_ROOT,
        "The lab GPU budget is 400 hours",
        trust="trusted",
        provenance=origin("user", f"user:{ALICE}"),
    )
    assert await stores.memory.get(READER, memory_id) is not None
    with pytest.raises(MemoryForbidden):
        await stores.memory.update(
            READER, memory_id, MemoryChanges(content="x"), 1, stores.clock.now()
        )
    with pytest.raises(MemoryForbidden):
        await stores.memory.feedback(READER, memory_id, "wrong", stores.clock.now())
    with pytest.raises(MemoryNotFound):
        await stores.memory.retract(OUTSIDER, memory_id, stores.clock.now())
    editor = TenantContext(BOB, (LAB,), (LAB,))
    source = origin("user", f"user:{BOB}")
    updated = await stores.memory.update(
        editor,
        memory_id,
        MemoryChanges(summary="Lab budget", source=("trusted", source)),
        1,
        stores.clock.now(),
    )
    assert (updated.trust, updated.provenance) == ("untrusted", source)
    assert updated.content == "The lab GPU budget is 400 hours"


@pytest.mark.integration
async def test_memory_read_policy_evaluates_the_current_tenant(
    memory_db: Database, migrated_database: DatabaseUrls
) -> None:
    personal, shared, public = (UUID(int=number) for number in (2140, 2141, 2142))
    items = (personal, shared, public)
    owner_dsn = psycopg_url(migrated_database.admin)
    with psycopg.connect(owner_dsn) as conn, conn.cursor() as cursor:
        cursor.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
            "VALUES (%s, 'user', %s, 'project')",
            (ALICE_ROOT, ALICE),
        )
        cursor.executemany(
            "INSERT INTO public.memory_items "
            "(id, owner_kind, owner_id, scope_id, kind, content, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, 'fact', 'Policy fixture', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            (
                (personal, "user", ALICE, ALICE_ROOT),
                (shared, "group", LAB, LAB_ROOT),
                (public, "global", GLOBAL_OWNER_ID, GLOBAL_ROOT),
            ),
        )
    try:
        sql = "SELECT id FROM public.memory_items WHERE id = ANY($1::uuid[])"
        for tenant, expected in (
            (WRITER, set(items)),
            (READER, {shared, public}),
            (OUTSIDER, {public}),
        ):
            async with memory_db.tenant_transaction(tenant) as conn:
                await conn.execute("SET LOCAL plan_cache_mode = force_generic_plan")
                assert {row["id"] for row in await conn.fetch(sql, items)} == expected
        async with memory_db.unscoped_transaction() as conn:
            await conn.execute("SET LOCAL plan_cache_mode = force_generic_plan")
            assert await conn.fetch(sql, items) == []
    finally:
        with psycopg.connect(owner_dsn) as conn:
            conn.execute("DELETE FROM public.memory_items WHERE id = %s", (public,))


async def test_recall_ranks_by_text_vector_and_scope(stores: Stores) -> None:
    project = await stores.project()
    other = await stores.project("other")
    gpu = await stores.remember(
        2130, project, "Training runs use the A100 GPU node", importance=0.9
    )
    cpu = await stores.remember(2131, project, "Data cleaning runs on CPU workers")
    side = await stores.remember(2132, other, "The other GPU cluster is retired")
    await stores.remember(2133, LAB_ROOT, "Lab GPU reservations open on Mondays", kind="procedure")

    hits = await stores.memory.recall(
        WRITER, RecallQuery((project,), "gpu node"), stores.clock.now()
    )
    assert [hit.item.id for hit in hits] == [gpu]
    both = await stores.memory.recall(
        WRITER, RecallQuery((project, other), "GPU"), stores.clock.now()
    )
    assert [hit.item.id for hit in both] == [gpu, side]
    assert both[0].parts["scope"] == 1.0 and both[1].parts["scope"] == 0.5
    group = await stores.memory.recall(
        READER, RecallQuery((LAB_ROOT,), "gpu", kinds=("procedure",)), stores.clock.now()
    )
    assert len(group) == 1 and group[0].item.kind == "procedure"
    assert (
        await stores.memory.recall(OUTSIDER, RecallQuery((project,), "gpu"), stores.clock.now())
        == []
    )

    now = stores.clock.now()
    await stores.memory.store_embedding(WRITER, cpu, Embedding("test-embed", (1.0, 0.0)), now)
    await stores.memory.store_embedding(WRITER, gpu, Embedding("test-embed", (0.0, 1.0)), now)
    vector = RecallQuery(
        (project,), "workers", embedding=Embedding("test-embed", (0.9, 0.1)), touch=False
    )
    ranked = await stores.memory.recall(WRITER, vector, now)
    assert [hit.item.id for hit in ranked] == [cpu, gpu]
    assert ranked[0].parts["relevance"] > ranked[1].parts["relevance"]
    used = await stores.memory.get(WRITER, gpu)
    assert used is not None and used.use_count == 2 and used.last_used_at == now

    stale = await stores.memory.feedback(WRITER, gpu, "stale", now)
    assert stale.valid_until == now
    after = await stores.memory.recall(WRITER, RecallQuery((project,), "gpu"), now)
    assert after == []
    wrong = await stores.memory.feedback(WRITER, cpu, "wrong", now)
    assert wrong.status == "archived" and wrong.feedback == -1
    with pytest.raises(MemoryConflict):
        await stores.memory.feedback(WRITER, cpu, "archive", now)
    back = await stores.memory.feedback(WRITER, cpu, "restore", now)
    assert (back.status, back.feedback, back.statement_at) == ("active", -1, now)
    kept = await stores.memory.feedback(WRITER, cpu, "archive", now)
    assert kept.status == "archived" and kept.feedback == -1
    archived = await stores.memory.browse(WRITER, MemoryBrowse(at=now, status="archived"))
    assert [item.id for item in archived] == [cpu]


async def test_writer_prefers_vector_neighbors_with_text_as_a_fallback(stores: Stores) -> None:
    project = await stores.project()
    close = await stores.remember(2134, project, "Runs use the CPU node", importance=0.1)
    far = await stores.remember(2135, project, "Training runs use the GPU node", importance=0.9)
    text_only = await stores.remember(2136, project, "GPU work is limited to the pilot")
    now = stores.clock.now()
    embedding = Embedding("test-embed", (1.0, 0.0))
    await stores.memory.store_embedding(WRITER, close, embedding, now)
    await stores.memory.store_embedding(WRITER, far, Embedding("test-embed", (0.0, 1.0)), now)
    ordinary = await stores.memory.recall(
        WRITER, RecallQuery((project,), "GPU", embedding=embedding, touch=False), now
    )
    writer = await stores.memory.recall(
        WRITER,
        RecallQuery((project,), "GPU", embedding=embedding, touch=False, vector_first=True),
        now,
    )
    fallback = await stores.memory.recall(
        WRITER, RecallQuery((project,), "GPU", touch=False, vector_first=True), now
    )
    assert ordinary[0].item.id == far
    assert [result.item.id for result in writer] == [close, far, text_only]
    assert [result.item.id for result in fallback] == [far, text_only]


@pytest.mark.integration
async def test_memory_writes_queue_local_embeddings_in_the_same_transaction(
    memory_db: Database, migrated_database: DatabaseUrls
) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(memory_db, clock)
    memory = PostgresMemoryStore(memory_db, events, embedding_model=QWEN)
    queue = PostgresJobQueue(memory_db, kinds=(EMBED_MEMORY,))
    usage = PostgresUsageStore(memory_db, events)
    worker = Worker(queue, clock)
    vectors = (1.0,) + (0.0,) * (DIMENSIONS - 1)
    sent = []

    class Encoder:
        model = QWEN

        async def embed(self, texts, *, purpose="document"):
            sent.extend(texts)
            return EmbedResult(model=QWEN, vectors=[vectors], input_tokens=3)

    register_memory_embeddings(worker, memory_db, EmbeddingGateway(Encoder(), usage, clock), clock)
    scope = await PostgresScopeStore(memory_db, events).create(
        WRITER, ALICE_ROOT, "project", "embeddings", None, clock.now()
    )
    draft = MemoryDraft(UUID(int=2161), scope.id, "fact", "Mixed language model fixture")
    try:
        with pytest.raises(RuntimeError, match="rollback"):
            async with memory_db.unit_of_work(WRITER) as unit:
                await memory.remember(WRITER, draft, clock.now(), work=unit)
                raise RuntimeError("rollback")
        assert await worker.run_once() == 0
        await memory.remember(WRITER, draft, clock.now())
        query = RecallQuery((scope.id,), "unrelated", embedding=Embedding(QWEN, vectors))
        assert not await memory.recall(WRITER, query, clock.now())
        assert await worker.run_once() == 1
        assert sent == [draft.content]
        (found,) = await memory.recall(WRITER, query, clock.now())
        assert found.item.id == draft.id
        assert not await memory.recall(OUTSIDER, query, clock.now())

        await memory.update(
            WRITER, draft.id, MemoryChanges(content="Revised fixture"), 1, clock.now()
        )
        await memory.store_embedding(
            WRITER, draft.id, Embedding(QWEN, vectors), clock.now(), expected_content=draft.content
        )
        assert not await memory.recall(WRITER, query, clock.now())
        assert await worker.run_once() == 1
        assert sent[-1] == "Revised fixture"
        assert await worker.run_once() == 0

        # An outage makes the job wait; it keeps its attempts and asks the loop to rest.
        await memory.update(WRITER, draft.id, MemoryChanges(content="Third"), 2, clock.now())
        rests = []
        waiting = Worker(queue, clock)

        class Down:
            model = QWEN

            async def embed(self, texts, *, purpose="document"):
                raise EmbeddingUnavailable("fixture")

        register_memory_embeddings(
            waiting,
            memory_db,
            EmbeddingGateway(Down(), usage, clock),
            clock,
            lambda: rests.append(1),
        )
        for _ in range(12):
            assert await waiting.run_once() == 1
            assert await waiting.run_once() == 0
            clock.advance(timedelta(minutes=1, seconds=1))
        assert len(rests) == 12
        assert await worker.run_once() == 1 and sent[-1] == "Third"
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM admin.jobs WHERE owner_id = %s AND kind = %s", (ALICE, EMBED_MEMORY)
            )
            conn.execute("DELETE FROM public.usage_hourly WHERE owner_id = %s", (ALICE,))
            conn.execute("DELETE FROM public.usage_records WHERE owner_id = %s", (ALICE,))


def test_recall_and_embedding_limits() -> None:
    with pytest.raises(InvalidMemory):
        RecallQuery((), "x")
    with pytest.raises(InvalidMemory):
        RecallQuery(("user:x",), " ")
    with pytest.raises(InvalidMemory):
        Embedding("bad model", (1.0,))
    with pytest.raises(InvalidMemory):
        Embedding("ok", (float("inf"),))


async def test_chinese_recall_and_search(stores: Stores) -> None:
    project = await stores.project()
    gpu = await stores.remember(2140, project, "训练任务使用 A100 显卡节点")
    await stores.remember(2141, project, "数据清洗在 CPU 节点上运行")
    hits = await stores.memory.recall(WRITER, RecallQuery((project,), "显卡"), stores.clock.now())
    assert [hit.item.id for hit in hits] == [gpu]
    assert [item.id for item in await stores.memory.search(WRITER, "A100 训练")] == [gpu]
    assert await stores.memory.search(READER, "训练") == []


async def test_search_checks_expiration_before_ranking_limit(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    valid = await stores.remember(2142, project, "schedule", valid_until=now + timedelta(hours=1))
    later = now + timedelta(minutes=5)
    await stores.remember(2143, project, "schedule", valid_until=later)
    result = await stores.memory.search(WRITER, "schedule", limit=1, at=later)
    assert [row.id for row in result] == [valid]
    assert not await stores.memory.search(WRITER, "schedule", limit=1, at=now + timedelta(hours=1))


@pytest.mark.integration
async def test_recall_checks_phrases_and_falls_back_without_cutting_off_common_terms(
    memory_db: Database,
) -> None:
    clock = SystemClock()
    events = PostgresEventLog(memory_db, clock)
    db = PostgresMemoryStore(memory_db, events)
    scopes = PostgresScopeStore(memory_db, events)
    project = (await scopes.create(WRITER, ALICE_ROOT, "project", "recall", None, clock.now())).id
    async with memory_db.tenant_transaction(WRITER) as conn:
        await conn.execute(
            """
            INSERT INTO public.memory_items
              (id,owner_kind,owner_id,scope_id,kind,content,created_at,updated_at)
            SELECT ('01937fc9-2900-7000-8765-' || lpad(n::text,12,'0'))::uuid,
              'user',$1,$2,'fact','common', $3, $3
            FROM generate_series(1,4097) AS n
        """,
            ALICE,
            ALICE_ROOT,
            clock.now(),
        )
    wanted = UUID("01937fc9-2900-7000-8765-000000004098")
    for key, text in (
        (wanted, "common 光谱校准 标签23"),
        (UUID(int=2174), "光谱校验后对准 标签23"),
        (UUID(int=2175), "光谱校准 标签24"),
    ):
        await db.remember(WRITER, MemoryDraft(key, project, "fact", text), clock.now())

    # The only in-scope result for "common" follows 4,097 out-of-scope matches.
    # The rare numeric term alone cannot distinguish the two Chinese phrases.
    for text in ("common", "光谱校准 标签23"):
        query = RecallQuery((project,), text, touch=False)
        assert [hit.item.id for hit in await db.recall(WRITER, query, clock.now())] == [wanted]
        assert not await db.recall(OUTSIDER, query, clock.now())
        search = ContextSearch((project,), text, clock.now(), include_personal=False)
        source = PostgresContextSource(memory_db)
        assert [piece.id for piece in await source.candidates(WRITER, search)] == [wanted]
        assert not await source.candidates(OUTSIDER, search)
    assert not await db.recall(WRITER, RecallQuery((project,), "!!!"), clock.now())
    assert not await source.candidates(WRITER, replace(search, text="!!!"))
