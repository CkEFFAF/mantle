"""Measure real hybrid recall and compilation with 100,000 embedded memories."""

import json
import os
from pathlib import Path
from time import perf_counter
from uuid import UUID

import psycopg
import pytest
from conftest import ALICE, ALICE_ROOT, BOB, BOB_ROOT, DatabaseUrls, psycopg_url

from mantle.bench.http_reads import p95
from mantle.context.protocol import KnowledgeBoundary
from mantle.context.scoring import mmr, rank_candidates
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.context_compilation import ContextCompilation
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.context_protocol import ContextSearch
from mantle.substrate.context_source import _CANDIDATES, PostgresContextSource
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.scopes import PostgresScopeStore

ROOT = Path(__file__).resolve().parents[2]
ROWS, SAMPLES, DIM = 100_000, 40, 1024
VISIBLE = f"{ALICE_ROOT}/project:compiler-benchmark"
HIDDEN = f"{ALICE_ROOT}/project:compiler-benchmark-hidden"
BOT_ID = UUID(int=78_150)
MODEL = "Qwen/Qwen3-Embedding-0.6B"
QUERIES = ("光谱校准", "分层抽样", "gradient descent", "causal inference")
TARGETS = (493, 10_278, 43_225, 92_443)
_PREFIX = "01937fc9-2900-7000-8300-"
_IDENTITY = "(CAST(%s AS text) || pg_catalog.lpad(n::text, 12, '0'))::uuid"
_SEED = f"""
    INSERT INTO public.memory_items (
      id, owner_kind, owner_id, scope_id, kind, content, trust, provenance, created_at, updated_at
    )
    SELECT {_IDENTITY}, 'user', %s, %s, 'fact',
      (CASE WHEN n = ANY(%s::integer[]) THEN 'Control result ' WHEN n %% 512 = 0 THEN %s
        ELSE 'Inventory observation ' END) || ' ' || n::text,
      'trusted', %s::jsonb, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
    FROM pg_catalog.generate_series(1, %s) AS n
"""
_POOL = """
    CREATE TEMPORARY TABLE context_load_vectors ON COMMIT DROP AS
    SELECT n, pg_catalog.array_agg(
      (pg_catalog.hashint8(n::bigint * 512 + i) / 2147483648.0::float)::real
      ORDER BY i)::public.vector AS embedding
    FROM pg_catalog.generate_series(1, 317) AS n
    CROSS JOIN pg_catalog.generate_series(1, 512) AS i GROUP BY n
"""
_EMBED = f"""
    INSERT INTO public.memory_embeddings (memory_id, owner_kind, owner_id, model, dim, embedding, created_at)
    SELECT {_IDENTITY}, 'user', %s, %s, 1024,
      a.embedding OPERATOR(public.||) b.embedding, CURRENT_TIMESTAMP
    FROM pg_catalog.generate_series(1, %s) AS n
    CROSS JOIN LATERAL (SELECT COALESCE((%s::integer[])[n], n) - 1 AS position) AS v
    JOIN context_load_vectors AS a(vector_no, embedding) ON a.vector_no = 1 + v.position %% 317
    JOIN context_load_vectors AS b(vector_no, embedding) ON b.vector_no = 1 + v.position / 317
"""


def _seed(urls: DatabaseUrls) -> tuple[str, str, list[Embedding]]:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        index = connection.execute(
            "SELECT pg_get_indexdef('public.memory_embeddings_qwen3_idx'::regclass)"
        ).fetchone()
        assert index is not None
        # Bulk build with the migration's index definition on the disposable database.
        connection.execute("DROP INDEX public.memory_embeddings_qwen3_idx")
        connection.execute(_POOL)
        for scope in (VISIBLE, HIDDEN):
            connection.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id) "
                "VALUES (%s, 'user', %s, 'project', %s)",
                (scope, ALICE, ALICE_ROOT),
            )
        for owner, scope, prefix, model, count in (
            (ALICE, VISIBLE, _PREFIX, MODEL, ROWS),
            (ALICE, HIDDEN, "01937fc9-2900-7000-8500-", MODEL, 4),
            (BOB, BOB_ROOT, "01937fc9-2900-7000-8600-", MODEL, 4),
            (ALICE, VISIBLE, "01937fc9-2900-7000-8400-", "other-model", 4),
        ):
            provenance = json.dumps({"kind": "user", "ref": f"user:{owner}"})
            assert (
                connection.execute(
                    _SEED,
                    (prefix, owner, scope, list(TARGETS), " ".join(QUERIES), provenance, count),
                ).rowcount
                == count
            )
            assert (
                connection.execute(
                    _EMBED, (prefix, owner, model, count, [] if count == ROWS else list(TARGETS))
                ).rowcount
                == count
            )
        # A parallel HNSW build reserves maintenance_work_mem in the container's
        # shared memory. Build in the leader's own memory on small /dev/shm mounts.
        # This transaction ends before either timed query or compilation starts.
        connection.execute("SET LOCAL max_parallel_maintenance_workers = 0")
        connection.execute("SET LOCAL maintenance_work_mem = '768MB'")
        connection.execute(index[0])
        # Perturb a precomputed query from each marked neighbor. The source text
        # omits the query terms, so full-text matching alone cannot pass.
        vectors = []
        for target in TARGETS:
            row = connection.execute(
                "SELECT embedding::text FROM public.memory_embeddings "
                "WHERE owner_id = %s AND memory_id = %s AND model = %s",
                (ALICE, UUID(f"{_PREFIX}{target:012}"), MODEL),
            ).fetchone()
            assert row is not None
            coordinates = json.loads(row[0])
            coordinates[0] += 0.001
            vectors.append(Embedding(MODEL, tuple(coordinates)))
        versions = connection.execute(
            "SELECT current_setting('server_version'), extversion FROM pg_extension "
            "WHERE extname = 'vector'"
        ).fetchone()
        assert versions is not None
    with psycopg.connect(psycopg_url(urls.admin), autocommit=True) as connection:
        connection.execute("VACUUM (ANALYZE) public.memory_items")
        connection.execute("VACUUM (ANALYZE) public.memory_embeddings")
        connection.execute("VACUUM (ANALYZE) public.memory_search_terms")
    return str(versions[0]), str(versions[1]), vectors


@pytest.mark.integration
async def test_context_load(migrated_database: DatabaseUrls) -> None:
    postgres, pgvector, vectors = _seed(migrated_database)
    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    recall_ms, compile_ms = [], []
    try:
        ctx, clock = TenantContext(ALICE), SystemClock()
        events = PostgresEventLog(database, clock)
        bot = await PostgresBotStore(database, events).create(
            ctx,
            BotDraft(
                BOT_ID,
                "compiler-load",
                "Load fixture",
                "#345678",
                sample_template(),
                projects=(VISIBLE,),
            ),
            clock.now(),
        )
        boundary = KnowledgeBoundary(ALICE, bot.scope_id, tuple(bot.projects))
        source = PostgresContextSource(database)
        compilation = ContextCompilation(
            source=source,
            conversations=PostgresConversationStore(database, events),
            memory=PostgresMemoryStore(database, events),
            refs=PostgresRefStore(database, events),
            records=PostgresRecordStore(database, events),
            scopes=PostgresScopeStore(database, events),
            clock=clock,
        )
        compiler = ContextCompiler(TokenEstimator())
        for sample in range(SAMPLES + len(QUERIES)):
            index = sample % len(QUERIES)
            query, embedding, now = QUERIES[index], vectors[index], clock.now()
            wanted = UUID(f"{_PREFIX}{TARGETS[index]:012}")
            start = perf_counter()
            found = await source.candidates(
                ctx, ContextSearch(boundary.roots(), query, now, embedding)
            )
            ranked = mmr(rank_candidates(query, found, boundary, now, explicit=True))
            recall = (perf_counter() - start) * 1000
            assert all(piece.scope_id == VISIBLE for piece in found)
            if sample == 0 and os.environ.get("MANTLE_TEST_CONTEXT_EXPLAIN"):
                async with database.tenant_transaction(ctx) as conn:
                    await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                    await conn.execute("SET LOCAL hnsw.ef_search = 200")
                    rows = await conn.fetch(
                        "EXPLAIN (ANALYZE, BUFFERS) " + _CANDIDATES,
                        ALICE_ROOT,
                        list(boundary.roots()),
                        query,
                        MODEL,
                        DIM,
                        embedding.literal(),
                        now,
                        False,
                        [],
                        None,
                        None,
                        True,
                        bot.id,
                        None,
                        True,
                    )
                    print("\n".join(row[0] for row in rows))
                    print(
                        "target",
                        await conn.fetchrow(
                            "SELECT memory_id, embedding OPERATOR(public.<=>) $2::text::public.vector AS distance "
                            "FROM public.memory_embeddings WHERE memory_id = $1",
                            wanted,
                            embedding.literal(),
                        ),
                    )
            assert any(row.piece.id == wanted and row.piece.text_rank is None for row in ranked), (
                query,
                recall,
                [(piece.id, piece.similarity) for piece in found if piece.vector_rank][:5],
            )
            start = perf_counter()
            prepared = await compilation.prepare(
                ctx,
                bot,
                query=query,
                instructions="Use the relevant test data.",
                window_tokens=8192,
                output_tokens=1024,
                embedding=embedding,
            )
            compiled, _ = compiler.fit(prepared, (8192,))
            latency = (perf_counter() - start) * 1000
            assert wanted in {item.id for item in compiled.included}
            if sample >= len(QUERIES):
                recall_ms.append(recall)
                compile_ms.append(latency)
    finally:
        await database.close()

    report = {
        "postgres": postgres,
        "pgvector": pgvector,
        "embedded_memories": ROWS,
        "dimensions": DIM,
        "samples": SAMPLES,
        "recall_p95_ms": round(p95(recall_ms), 2),
        "compile_p95_ms": round(p95(compile_ms), 2),
    }
    evidence = json.dumps(report, indent=2) + "\n"
    print(evidence, end="")
    report_path = os.environ.get("MANTLE_TEST_CONTEXT_COMPILE_REPORT")
    if report_path:
        Path(report_path).write_text(evidence, encoding="utf-8")
    budgets = json.loads((ROOT / "bench/budgets.json").read_text("utf-8"))
    assert report["recall_p95_ms"] < budgets["memory_recall_p95_ms"]
    assert report["compile_p95_ms"] < budgets["context_compile_p95_ms"]
