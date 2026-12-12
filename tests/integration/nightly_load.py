"""Opt-in 10k nightly budget. Use only the disposable integration database."""

import json
from pathlib import Path
from time import perf_counter

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db
from test_nightly import ME, OWNER, ROOT
from test_nightly import nightly_db as nightly_db

from mantle.core.clock import SystemClock
from mantle.core.ids import UUID7Source
from mantle.memory.nightly import decide
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.nightly import PostgresNightStore
from mantle.substrate.nightly_protocol import Night
from mantle.substrate.scopes import PostgresScopeStore

MODEL = "Qwen/Qwen3-Embedding-0.6B"
_SEED = """
    INSERT INTO public.memory_items
       (id,owner_kind,owner_id,scope_id,kind,content,trust,provenance,tier,
        created_at,updated_at,valid_until,recalled_runs,used_runs)
    SELECT ('01937fc9-2900-7000-8500-'||lpad(n::text,12,'0'))::uuid, 'user',%s,%s,
       'fact','Sample prediction '||n::text,'internal','{"kind":"bot","ref":"bot:lab"}'::jsonb,
       CASE WHEN n%%8=3 THEN 'tentative' ELSE 'observed' END,
       CURRENT_TIMESTAMP-CASE WHEN n%%8=2 THEN interval '182 days' ELSE interval '5 days' END,
       CURRENT_TIMESTAMP,CASE WHEN n%%8=1 THEN CURRENT_TIMESTAMP-interval '1 day' END,
       CASE WHEN n%%8 IN (3,4) THEN 5 ELSE 0 END, CASE WHEN n%%8=3 THEN 3 ELSE 0 END
    FROM generate_series(1,10000)n
"""
_VECTORS = """
    INSERT INTO public.memory_embeddings (owner_kind,owner_id,memory_id,model,dim,embedding,created_at)
    SELECT 'user',%s,('01937fc9-2900-7000-8500-'||lpad(n::text,12,'0'))::uuid,%s,1024,
      ARRAY(SELECT (pg_catalog.hashint4((CASE WHEN n%%80=7 THEN n-1 ELSE n END)*1024+k)%%1000)::real
            FROM generate_series(1,1024) k)::public.vector,CURRENT_TIMESTAMP
    FROM generate_series(1,10000)n
"""


@pytest.mark.integration
async def test_maintenance_budget(nightly_db: Database, migrated_database: DatabaseUrls) -> None:
    db = nightly_db
    clock = SystemClock()
    events = PostgresEventLog(db, clock)
    await PostgresScopeStore(db, events).create(ME, ROOT, "project", "perf", None, clock.now())
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(_SEED, (OWNER, ROOT))
        conn.execute(_VECTORS, (OWNER, MODEL))
        conn.execute("ANALYZE public.memory_items")
        conn.execute("ANALYZE public.memory_embeddings")
    print("Loaded 10000 memories and 1024-dimensional vectors", flush=True)
    repo = PostgresNightStore(db, events, UUID7Source(clock))
    start = perf_counter()
    night = Night(OWNER, clock.now().date())
    batches = 1
    while not await repo.step(ME, night, clock.now(), decide, MODEL):
        if batches % 10 == 0:
            print(f"pages={batches} elapsed={perf_counter() - start:.2f}s", flush=True)
        batches += 1
    elapsed = perf_counter() - start
    async with db.tenant_transaction(ME) as conn:
        totals = await conn.fetchval(
            "SELECT totals FROM public.memory_nights WHERE owner_id=$1", OWNER
        )
    print(f"nightly elapsed={elapsed:.2f}s pages={batches} totals={totals}")
    assert all(totals[k] == 1250 for k in ["expire", "archive", "demote", "promote"])
    assert totals["supersede"] >= 100
    budgets = json.loads(
        (Path(__file__).resolve().parents[2] / "bench" / "budgets.json").read_text("utf8")
    )
    assert elapsed < budgets["memory_nightly_10000_seconds"]
