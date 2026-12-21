"""Run-specific approvals share a contract with PostgreSQL; verify reads on real rows."""

import asyncio
from collections.abc import AsyncIterator
from itertools import count

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_workspace_store import ME, NOW, ONE, OTHER, THEM, TWO, uid
from test_workspace_store import workspace_db as workspace_db

from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_grants import PostgresMemoryGrantStore
from mantle.substrate.memory_grants_fakes import FakeMemoryGrantStore
from mantle.substrate.memory_grants_protocol import MemoryGrantStore
from mantle.substrate.memory_protocol import (
    InvalidMemory,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryNotFound,
    Readers,
    RecallQuery,
)

A, B, RUN, SECOND = map(uid, range(750, 754))
ROOT = f"user:{OWNER}"


@pytest.fixture
async def consent_db(
    workspace_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    url = psycopg_url(migrated_database.admin)
    clock = FakeClock(NOW)
    memory = PostgresMemoryStore(workspace_db, PostgresEventLog(workspace_db, clock))
    try:
        for key in (A, B):
            await memory.remember(
                ME,
                MemoryDraft(
                    key,
                    ROOT,
                    "fact",
                    "anemone classified",
                    sensitivity="sensitive",
                    readers=Readers("bots", (ONE,)),
                ),
                NOW,
            )
        with psycopg.connect(url) as conn:
            for i, run in enumerate((RUN, SECOND)):
                conn.execute(
                    """INSERT INTO public.tasks(id,owner_kind,owner_id,bot_id,title,status,created_by,created_at,updated_at)
                    VALUES (%s,'user',%s,%s,'test','running','{}',%s,%s)""",
                    (uid(760 + i), OWNER, ONE, NOW, NOW),
                )
                conn.execute(
                    """INSERT INTO public.runs(id,owner_kind,owner_id,task_id,bot_id,attempt,status,started_at)
                    VALUES (%s,'user',%s,%s,%s,1,'running',%s)""",
                    (run, OWNER, uid(760 + i), ONE, NOW),
                )
        yield workspace_db
    finally:
        with psycopg.connect(url) as conn:
            conn.execute("DELETE FROM public.runs WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.memory_items WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.events WHERE owner_id=%s", (OWNER,))


def postgres(db: Database) -> PostgresMemoryGrantStore:
    ids = count(800)
    return PostgresMemoryGrantStore(db, FakeClock(NOW), lambda: uid(next(ids)))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def grants(request: pytest.FixtureRequest) -> MemoryGrantStore:
    if request.param == "postgres":
        return postgres(request.getfixturevalue("consent_db"))
    return FakeMemoryGrantStore(
        {(OWNER, k, ONE): 1 for k in (A, B)}, {(OWNER, ONE, r) for r in (RUN, SECOND)}
    )


async def test_batch_and_scope(grants: MemoryGrantStore) -> None:
    assert not await grants.request(THEM, OTHER, RUN, (A,), NOW)
    assert not await grants.request(ME, TWO, RUN, (A,), NOW)
    assert not await grants.request(ME, ONE, uid(1), (B,), NOW)
    assert not await grants.request(ME, ONE, RUN, (), NOW)
    assert await grants.request(ME, ONE, RUN, (B, A, B, uid(45)), NOW)
    assert not await grants.request(ME, ONE, RUN, (A,), NOW)
    assert len(await grants.grants(ME, NOW)) == 2
    assert not await grants.grants(THEM, NOW, memory_id=A)
    for mode in ("once", "always", "deny", "revoke"):
        with pytest.raises(MemoryNotFound):
            await grants.decide(THEM, A, ONE, mode, NOW)
    with pytest.raises(MemoryNotFound):
        await grants.decide(ME, A, TWO, "always", NOW)
    with pytest.raises(MemoryConflict):
        await grants.decide(ME, A, ONE, "once", NOW, version=2)
    await grants.decide(ME, B, ONE, "deny", NOW)
    with pytest.raises(MemoryNotFound):
        await grants.decide(ME, B, ONE, "once", NOW)
    await grants.decide(ME, A, ONE, "once", NOW)
    (only,) = await grants.grants(ME, NOW)
    assert only.run_id == RUN and only.state == "approved"
    await grants.decide(ME, A, ONE, "revoke", NOW)
    assert not await grants.grants(ME, NOW)


async def test_ambiguous_consent_and_race(grants: MemoryGrantStore) -> None:
    results = await asyncio.gather(*(grants.request(ME, ONE, RUN, (A,), NOW) for _ in range(4)))
    assert sum(results) == 1
    assert await grants.request(ME, ONE, SECOND, (A,), NOW)
    with pytest.raises(InvalidMemory):
        await grants.decide(ME, A, ONE, "once", NOW)
    outcomes = await asyncio.gather(
        *(grants.decide(ME, A, ONE, "once", NOW, run_id=RUN) for _ in range(2)),
        return_exceptions=True,
    )
    assert outcomes.count(None) == 1 and sum(isinstance(o, MemoryNotFound) for o in outcomes) == 1
    await grants.decide(ME, A, ONE, "always", NOW, run_id=SECOND)
    (only,) = await grants.grants(ME, NOW, memory_id=A)
    assert only.state == "approved" and only.run_id is None


@pytest.mark.integration
async def test_reads_rechecked_before_scoring_and_revoked_on_edit(
    consent_db: Database, migrated_database: DatabaseUrls
) -> None:
    grant = postgres(consent_db)
    store = PostgresMemoryStore(consent_db, PostgresEventLog(consent_db, FakeClock(NOW)))
    query = RecallQuery((ROOT,), "anemone", bot_id=ONE, run_id=RUN)
    assert not await store.recall(ME, query, NOW)
    assert await grant.request(ME, ONE, RUN, (A, B), NOW)
    assert await store.get(ME, A, bot_id=ONE, run_id=RUN) is None
    await grant.decide(ME, A, ONE, "once", NOW, run_id=RUN)
    assert [h.item.id for h in await store.recall(ME, query, NOW)] == [A]
    assert await store.get(ME, A, bot_id=ONE, run_id=SECOND) is None
    assert await store.get(ME, A, bot_id=TWO, run_id=RUN) is None
    assert await store.get(ME, A, bot_id=ONE) is None
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("UPDATE public.runs SET status='done',ended_at=%s WHERE id=%s", (NOW, RUN))
        payloads = conn.execute(
            "SELECT payload FROM public.events WHERE owner_id=%s AND type='memory.sensitive_requested'",
            (OWNER,),
        ).fetchall()
        assert (
            len(payloads) == 1 and payloads[0][0]["count"] == 2 and "anemone" not in str(payloads)
        )
    assert not await store.recall(ME, query, NOW)
    assert not await grant.grants(ME, NOW)
    with pytest.raises(MemoryNotFound):
        await grant.decide(ME, B, ONE, "once", NOW, run_id=RUN)
    await grant.decide(ME, A, ONE, "always", NOW)
    assert await store.get(ME, A, bot_id=ONE) is not None
    assert await store.get(ME, A, bot_id=TWO) is None
    await grant.decide(ME, A, ONE, "revoke", NOW)
    assert await store.get(ME, A, bot_id=ONE) is None
    await grant.decide(ME, A, ONE, "always", NOW)
    await store.update(ME, A, MemoryChanges(content="changed"), 1, NOW)
    assert await store.get(ME, A, bot_id=ONE) is None
    assert await store.get(ME, A) is not None
    assert not await grant.grants(ME, NOW)
