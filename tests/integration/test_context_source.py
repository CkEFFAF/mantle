from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import BOB, BOB_ROOT, DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.substrate.context_protocol import ContextSearch
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import Embedding, MemoryDraft
from mantle.substrate.scopes import PostgresScopeStore

PERSONAL, PROJECT, HIDDEN, EPISODE = (UUID(int=78_120 + i) for i in range(4))
OWNER = UUID(int=78_110)
ROOT = f"user:{OWNER}"
CONVERSATION = UUID(int=78_124)


@pytest.mark.integration
async def test_candidates_fuse_episodes_and_memory_without_broadening_personal_scope(
    migrated_database: DatabaseUrls,
) -> None:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(db, clock)
    memory = PostgresMemoryStore(db, events)
    scopes = PostgresScopeStore(db, events)
    ctx = TenantContext(OWNER)
    user_source = origin("user", ROOT)
    cases = ("context-visible", "context-private")
    paths = [f"{ROOT}/project:{slug}" for slug in cases]
    try:
        for slug in cases:
            await scopes.create(ctx, ROOT, "project", slug, slug, clock.now())
        for memory_id, scope, title in (
            (PERSONAL, ROOT, "Nebula personal note"),
            (PROJECT, paths[0], "Nebula test report"),
            (HIDDEN, paths[1], "Nebula separate project"),
        ):
            await memory.remember(
                ctx,
                MemoryDraft(
                    memory_id, scope, "fact", title, trust="trusted", provenance=user_source
                ),
                clock.now(),
            )
        query_vector = Embedding("test-context-vector", (1.0, 0.0))
        await memory.store_embedding(ctx, PROJECT, query_vector, clock.now())
        await PostgresConversationStore(db, events).create(
            ctx, ConversationDraft(CONVERSATION, "project", paths[0]), clock.now()
        )
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """INSERT INTO public.episodes
                   (id, owner_kind, owner_id, scope_id, source_kind, source_id, started_at, ended_at,
                    title, summary, message_ids, trust, provenance, created_at, updated_at)
                   VALUES ($1, 'user', $2, $3, 'conversation', $5, $4, $4, 'Nebula checkpoint',
                    'Discussed the Nebula baseline', ARRAY[]::uuid[], 'untrusted',
                    '{"kind":"import","ref":"import:sample"}', $4, $4)""",
                EPISODE,
                OWNER,
                paths[0],
                clock.now(),
                CONVERSATION,
            )
        store = PostgresContextSource(db)
        request = ContextSearch((paths[0], ROOT, BOB_ROOT), "Nebula", clock.now(), query_vector)
        found = {piece.id: piece for piece in await store.candidates(ctx, request)}
        assert set(found) == {PERSONAL, PROJECT, EPISODE}
        assert found[PROJECT].text_rank is not None
        assert (found[PROJECT].vector_rank, found[PROJECT].similarity) == (1, 1.0)
        assert (found[EPISODE].kind, found[EPISODE].tier) == ("episode", "tentative")
        assert await store.candidates(TenantContext(BOB), request) == ()
        assert {
            piece.id
            for piece in await store.visible_pieces(
                ctx, (PROJECT,), (EPISODE,), clock.now(), include_archived=False
            )
        } == {PROJECT, EPISODE}
        assert not await store.visible_pieces(
            TenantContext(BOB), (PROJECT,), (EPISODE,), clock.now(), include_archived=True
        )
        before = clock.now() + timedelta(seconds=1)
        assert [piece.id for piece in await store.earlier(ctx, CONVERSATION, before)] == [EPISODE]
        assert not await store.earlier(ctx, CONVERSATION, clock.now())
        assert not await store.earlier(TenantContext(BOB), CONVERSATION, before)
        # A linked episode can quote the original memory even when the memory
        # itself no longer appears in lexical or vector results.
        for_bot = replace(request, bot_id=UUID(int=78_125))
        assert {p.id for p in await store.candidates(ctx, for_bot)} == {PERSONAL, PROJECT, EPISODE}
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """UPDATE public.memory_items SET episode_id=$2, readers='{"mode":"none"}'
                   WHERE id=$1""",
                PROJECT,
                EPISODE,
            )
        assert {p.id for p in await store.candidates(ctx, for_bot)} == {PERSONAL}
        assert not await store.visible_pieces(
            ctx, (PROJECT,), (EPISODE,), clock.now(), include_archived=True, bot_id=for_bot.bot_id
        )
        assert not await store.earlier(ctx, CONVERSATION, before, bot_id=for_bot.bot_id)
        assert [p.id for p in await store.earlier(ctx, CONVERSATION, before)] == [EPISODE]
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                "UPDATE public.memory_items SET episode_id=NULL,readers=NULL WHERE id=$1", PROJECT
            )
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                "UPDATE public.episodes SET status = 'archived' WHERE id = $1", EPISODE
            )
        assert EPISODE not in {piece.id for piece in await store.candidates(ctx, request)}
        assert not await store.visible_pieces(
            ctx, (), (EPISODE,), clock.now(), include_archived=False
        )
        explicit = replace(
            request,
            include_personal=False,
            include_archived=True,
            kinds=("episode",),
            since=clock.now() - timedelta(seconds=1),
            until=before,
        )
        assert [piece.id for piece in await store.candidates(ctx, explicit)] == [EPISODE]
        assert not await store.candidates(ctx, replace(explicit, until=clock.now()))

        # Lexeme equality only narrows the candidates. The exact Chinese phrase
        # must still match, and editing or deleting a memory updates its terms.
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                "UPDATE public.memory_items SET content = $2 WHERE id = $1", PROJECT, "光谱校准记录"
            )
            await conn.execute(
                "UPDATE public.memory_items SET content = $2 WHERE id = $1",
                PERSONAL,
                "光测谱测校测准",
            )
        phrase = replace(request, text="光谱校准", embedding=None)
        assert [piece.id for piece in await store.candidates(ctx, phrase)] == [PROJECT]
        assert not await store.candidates(TenantContext(BOB), phrase)
        async with db.tenant_transaction(TenantContext(BOB)) as conn:
            assert not await conn.fetchval(
                "SELECT 1 FROM public.memory_search_terms WHERE memory_id = $1 LIMIT 1", PROJECT
            )
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                "UPDATE public.memory_items SET status = 'deleted' WHERE id = $1", PROJECT
            )
            assert not await conn.fetchval(
                "SELECT 1 FROM public.memory_search_terms WHERE memory_id = $1 LIMIT 1", PROJECT
            )
        assert not await store.candidates(ctx, phrase)
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as admin:
            admin.execute("DELETE FROM public.episodes WHERE id = %s", (EPISODE,))
            admin.execute("DELETE FROM public.conversations WHERE id = %s", (CONVERSATION,))
            admin.execute(
                "DELETE FROM public.memory_items WHERE id = ANY(%s::uuid[])",
                ([PERSONAL, PROJECT, HIDDEN],),
            )
            admin.execute("DELETE FROM public.scopes WHERE id = ANY(%s::text[])", (paths,))
            admin.execute("DELETE FROM public.scopes WHERE id = %s", (ROOT,))
