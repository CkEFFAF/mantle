"""Shared nightly contract. The PostgreSQL tests also exercise grants and real queues."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.memory.nightly import decide
from mantle.ops.timers import Timers
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.auth import PostgresNightSchedule
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.context_protocol import ContextTrace, ContextTraceItem
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.episodes_fakes import InMemoryEpisodeStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.jobs_protocol import JobDraft, JobQueue
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_lineage import append_lineage, snapshot
from mantle.substrate.memory_policy import PostgresMemoryPolicyStore, StaleMemoryPolicy
from mantle.substrate.memory_protocol import EMBED_MEMORY, Embedding, MemoryDraft, MemoryStore
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.nightly import PostgresNightStore
from mantle.substrate.nightly_fakes import InMemoryNightStore
from mantle.substrate.nightly_protocol import (
    EXPIRE_QUESTIONS,
    NIGHTLY,
    SCHEDULE,
    Night,
    NightStore,
    Signals,
)
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import ScopeStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft
from mantle.worker import night_worker

ME = TenantContext(OWNER)
OTHER = TenantContext(STRANGER)
ROOT = f"user:{OWNER}"
MODEL = "test-model"
DAY = timedelta(days=1)


def key(i: int) -> UUID:
    return UUID(int=820000 + i)


@pytest.fixture
async def nightly_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.action_log WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.memory_nights WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.memory_policies WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.memory_items WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.episodes WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))
            conn.execute("DELETE FROM admin.jobs WHERE idempotency_key LIKE 'test:night:%'")


@dataclass
class Stores:
    repo: NightStore
    memory: MemoryStore
    scopes: ScopeStore
    queue: JobQueue
    db: Database | None

    async def signals(self, ident: UUID, recalled: int, used: int) -> None:
        if self.db:
            async with self.db.tenant_transaction(ME) as conn:
                await conn.execute(
                    "UPDATE public.memory_items SET recalled_runs=$2,used_runs=$3 WHERE id=$1",
                    ident,
                    recalled,
                    used,
                )
        else:
            assert isinstance(self.repo, InMemoryNightStore)
            self.repo.signals[ident] = Signals(recalled, used)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = SystemClock()
    if request.param == "postgres":
        db = request.getfixturevalue("nightly_db")
        log = PostgresEventLog(db, clock)
        return Stores(
            PostgresNightStore(db, log, UUID7Source()),
            PostgresMemoryStore(db, log),
            PostgresScopeStore(db, log),
            PostgresJobQueue(db, kinds=(EMBED_MEMORY,)),
            db,
        )
    events = InMemoryEventLog(clock)
    scopes = InMemoryScopeStore(events)
    memory = InMemoryMemoryStore(events, scopes)
    queue = InMemoryJobQueue()
    return Stores(
        InMemoryNightStore(memory, InMemoryEpisodeStore(), queue), memory, scopes, queue, None
    )


async def test_lifecycle_is_scoped_resumable_and_reversible(stores: Stores) -> None:
    repo, mem = stores.repo, stores.memory
    now = SystemClock().now()
    night = Night(OWNER, now.date())
    scope = await stores.scopes.create(ME, ROOT, "project", "maintenance", None, now)
    for i, age in [
        (1, 30),
        (2, 29),
        (3, 183),
        (4, 184),
        (5, 2),
        (6, 2),
        (7, 2),
        (8, 40),
        (9, 40),
        (10, 2),
        (11, 2),
    ]:
        await mem.remember(
            ME,
            MemoryDraft(
                key(i),
                scope.id,
                "todo" if i <= 2 else "fact",
                f"Item {i}",
                provenance=origin("user", ROOT) if i == 4 else origin("bot", "bot:night"),
                trust="trusted" if i == 4 else "internal",
                tier="confirmed" if i == 4 else "tentative",
                valid_until=now if i == 10 else None,
            ),
            now - age * DAY,
        )
    await stores.signals(key(5), 5, 0)
    await stores.signals(key(6), 4, 3)
    await stores.signals(key(7), 8, 1)
    await stores.signals(key(11), 4, 0)
    await mem.retract(ME, key(8), now - 31 * DAY)
    await mem.retract(ME, key(9), now - 29 * DAY)
    with pytest.raises(ValueError):
        await repo.step(OTHER, night, now, decide, None)
    with pytest.raises(ValueError):
        await repo.expire_questions(OTHER, night, now)
    if stores.db:
        stores.db.action_ids = UUID7Source()
    expired = await repo.expire_questions(ME, night, now)
    assert expired == 0
    done = await repo.step(ME, night, now, decide, None)
    assert not done
    results = await asyncio.gather(*(repo.step(ME, night, now, decide, None) for _ in range(2)))
    assert all(results)
    done = await repo.step(ME, Night(OWNER, night.day - DAY), now, decide, None)
    assert done
    found = [await mem.get(ME, key(i), include_deleted=True) for i in range(12)]
    assert found[1].status == "expired" and found[2].status == "active"
    assert found[3].status == "archived" and found[4].status == "active"
    assert found[5].importance == 0.25 and found[5].version == 2
    assert found[6].tier == "observed" and found[6].version == 2
    assert found[7].importance == found[11].importance == 0.5
    assert found[8] is None and found[9].status == "deleted"
    assert found[10].status == "expired"
    assert not await mem.get(OTHER, key(1))
    if stores.db:
        db = stores.db
        writer = PostgresMemoryWriterStore(db, PostgresEventLog(db, SystemClock()), UUID7Source())
        lineage = await writer.lineage(ME, key(6))
        assert lineage[0].actor["kind"] == "maintenance" and lineage[0].operation == "promote"
        undone = await writer.undo(ME, lineage[0].id, now)
        assert undone == "accepted"
        assert (await mem.get(ME, key(6))).tier == "tentative"
        actions = await PostgresActionStore(db).page(
            ME, scope=ROOT, actor="writer", before=None, limit=50
        )
        promoted = next(row for row in actions if row.target_id == key(6))
        assert promoted.action == "memory.promote" and promoted.undone_at == now
        async with db.tenant_transaction(OTHER) as conn:
            assert not await conn.fetch(
                "SELECT * FROM public.memory_nights WHERE owner_id=$1", OWNER
            )
        async with db.tenant_transaction(ME) as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM public.memory_lineage WHERE memory_id=$1", key(8)
                )
                == 0
            )
            deleted = await conn.execute("DELETE FROM public.memory_items WHERE id=$1", key(9))
            assert deleted == "DELETE 0"
            deleted = await conn.execute("DELETE FROM public.memory_items WHERE id=$1", key(4))
            assert deleted == "DELETE 0"
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM public.events WHERE owner_id=$1 AND type='memory.maintained'",
                    OWNER,
                )
                == 1
            )
    tomorrow = Night(OWNER, night.day + DAY)
    done = await repo.step(ME, tomorrow, now + DAY, decide, None)
    assert not done
    assert (await mem.get(ME, key(5))).importance == 0.25
    if stores.db:
        assert (await mem.get(ME, key(6))).tier == "tentative"


async def test_similar_evidence_and_embedding_jobs(stores: Stores) -> None:
    repo, mem, queue = stores.repo, stores.memory, stores.queue
    now = SystemClock().now()
    night = Night(OWNER, now.date())
    scope = await stores.scopes.create(ME, ROOT, "project", "preserve", None, now)
    for i in range(1, 8):
        await mem.remember(
            ME,
            MemoryDraft(
                key(i),
                scope.id if i == 3 else ROOT,
                "fact",
                f"Test report v{i}",
                trust="internal",
                provenance=origin("bot", "bot:lab"),
                tier="confirmed" if i == 4 else "observed",
            ),
            now,
        )
        if i != 7:
            await mem.store_embedding(
                ME,
                key(i),
                Embedding("prior" if i == 6 else MODEL, (1.0, 1.0 if i == 5 else 0.1 * i)),
                now,
            )
    done = await repo.step(ME, night, now, decide, MODEL)
    assert not done
    done = await repo.step(ME, night, now, decide, MODEL)
    assert done
    items = [await mem.get(ME, key(i)) for i in range(8)]
    assert items[2].status == "superseded" and items[2].superseded_by == key(1)
    assert all(items[i].status == "active" for i in (1, 3, 4, 5, 6, 7))
    tasks = await queue.claim("background", 10, 30, now)
    assert {t.payload["memory_id"] for t in tasks if t.owner_id == OWNER} == {
        str(key(6)),
        str(key(7)),
    }
    if stores.db:
        db = stores.db
        writer = PostgresMemoryWriterStore(db, PostgresEventLog(db, SystemClock()), UUID7Source())
        survivor = await writer.lineage(ME, key(1))
        merged = next(line for line in survivor if line.memory_id == key(2))
        undone = await writer.undo(ME, merged.id, now)
        assert undone == "accepted"
        assert (await mem.get(ME, key(2))).status == "active"
        assert (await mem.get(ME, key(1))).status == "active"


@pytest.mark.integration
async def test_uses_count_once_per_run_and_plain_recall_cannot_promote(
    nightly_db: Database,
) -> None:
    db = nightly_db
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(db, clock)
    await PostgresBotStore(db, events).create(
        ME, BotDraft(key(100), "ledger", "Ledger", "#345678", sample_template()), clock.now()
    )
    mem = PostgresMemoryStore(db, events)
    tasks = PostgresTaskStore(db, events)
    traces = PostgresContextTraceStore(db)
    for i in (1, 2):
        await mem.remember(
            ME,
            MemoryDraft(
                key(i),
                ROOT,
                "fact",
                f"Nebula evidence {i}",
                tier="tentative",
                provenance=origin("bot", "bot:lab"),
            ),
            clock.now(),
        )
    for i in range(5):
        await tasks.create(
            ME,
            TaskDraft(
                key(101 + i), key(100), "Examine evidence", {"kind": "user", "id": str(OWNER)}
            ),
            clock.now(),
        )
        run = await tasks.start_next(ME, key(100), key(201 + i), clock.now(), user_limit=10)
        assert run is not None
        trace = ContextTrace(
            run.id,
            tuple(ContextTraceItem(key(k), "fact", "recalled", 8) for k in [1, 2]),
            "a" * 64,
            16,
            clock.now(),
        )
        for _ in range(2):
            saved = await traces.save(ME, run, trace)
            assert saved
            if i < 3:
                await traces.mark_used(ME, run, frozenset({key(1)}), clock.now())
        async with db.tenant_transaction(ME) as conn:
            await conn.execute(
                "UPDATE public.runs SET status='done',ended_at=$2 WHERE id=$1", run.id, clock.now()
            )
    async with db.tenant_transaction(ME) as conn:
        rows = await conn.fetch(
            "SELECT recalled_runs,used_runs FROM public.memory_items WHERE owner_id=$1 ORDER BY id",
            OWNER,
        )
        assert [tuple(row) for row in rows] == [(5, 3), (5, 0)]
    repo = PostgresNightStore(db, events, UUID7Source(clock))
    await repo.step(ME, Night(OWNER, clock.now().date()), clock.now(), decide, None)
    assert (await mem.get(ME, key(1))).tier == "observed"
    assert (await mem.get(ME, key(2))).importance == 0.25


@pytest.mark.integration
async def test_policy_store_is_private_and_rechecks_stale_schedule(
    nightly_db: Database, migrated_database: DatabaseUrls
) -> None:
    db = nightly_db
    directory = PostgresNightSchedule(db)
    policies = PostgresMemoryPolicyStore(db)
    initial = await policies.get(ME)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as admin:
        admin.execute("UPDATE auth.users SET time_zone='UTC' WHERE id=%s", (OWNER,))
    now = datetime(2026, 3, 8, 3, tzinfo=UTC)
    target = Night(OWNER, now.date(), 5)

    changed = await policies.save(
        ME,
        initial.model_copy(
            update={
                "automatic_extraction": False,
                "maintenance_hour": 5,
                "decay_observations": True,
            }
        ),
    )
    assert changed.version == initial.version + 1
    assert await policies.get(ME) == changed
    assert await policies.get(OTHER) == initial
    with pytest.raises(StaleMemoryPolicy):
        await policies.save(ME, initial)
    assert not any(night.owner == OWNER for night, _ in await directory.due(now, None, False))
    due = now + timedelta(hours=2)
    assert (target, due) in await directory.due(due, None, False)

    clock = SystemClock()
    events = PostgresEventLog(db, clock)
    repo = PostgresNightStore(db, events, UUID7Source(clock))
    memory = PostgresMemoryStore(db, events)
    await PostgresScopeStore(db, events).roots(ME, clock.now())
    item = await memory.remember(
        ME,
        MemoryDraft(
            key(201),
            ROOT,
            "fact",
            "Observation",
            tier="observed",
            provenance=origin("bot", "bot:night"),
            trust="internal",
        ),
        now - 31 * DAY,
    )
    assert await repo.step(ME, Night(OWNER, now.date()), now, decide, None)
    before = await memory.get(ME, item.id)
    assert before and before.tier == "observed"
    await repo.step(ME, target, due, decide, None)
    after = await memory.get(ME, item.id)
    assert after and after.tier == "tentative"
    await policies.save(ME, changed.model_copy(update={"maintenance_hour": None}))
    assert (Night(OWNER, now.date(), None), now) in await directory.due(now, None, False)
    assert not any(night.owner == OWNER for night, _ in await directory.due(due, None, False))


@pytest.mark.integration
async def test_native_schedule_and_worker(
    nightly_db: Database, migrated_database: DatabaseUrls
) -> None:
    db = nightly_db
    directory = PostgresNightSchedule(db)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as admin:
        admin.execute("UPDATE auth.users SET time_zone='Asia/Kathmandu' WHERE id=%s", (OWNER,))
        admin.execute("UPDATE auth.users SET time_zone='America/New_York' WHERE id=%s", (STRANGER,))
    # UTC+05:45 and the New York daylight-saving transition.
    slot = datetime(2026, 3, 7, 21, tzinfo=UTC)
    assert (Night(OWNER, slot.date() + DAY), slot + timedelta(minutes=15)) in await directory.due(
        slot, None, False
    )
    midnight = slot - timedelta(hours=2)
    assert all(n.owner != OWNER for n, _ in await directory.due(midnight, None, True))
    assert (Night(OWNER, slot.date()), slot + timedelta(minutes=15) - DAY) in await directory.due(
        midnight - timedelta(hours=1), None, True
    )
    for moment in (
        datetime(2026, 3, 7, 8, tzinfo=UTC),
        datetime(2026, 3, 8, 7, tzinfo=UTC),
        datetime(2026, 11, 1, 8, tzinfo=UTC),
    ):
        assert (Night(STRANGER, moment.date()), moment) in await directory.due(moment, None, False)
        assert all(
            n.owner != STRANGER
            for n, _ in await directory.due(moment + timedelta(hours=1), None, False)
        )
        assert (Night(STRANGER, moment.date()), moment) in await directory.due(
            moment + timedelta(hours=2), None, True
        )
    now = SystemClock().now().replace(hour=21, minute=0, second=0, microsecond=0)
    clock = FakeClock(now)
    fake = InMemoryJobQueue()
    await Timers(fake, clock, context_enabled=True).tick()
    tick = next(j for j in await fake.claim("background", 10, 60, now) if j.kind == SCHEDULE)
    queue = PostgresJobQueue(db)
    await queue.enqueue(
        JobDraft(
            "background",
            SCHEDULE,
            now,
            "test:night:scheduler",
            payload={"hour": tick.payload["hour"]},
        ),
        now,
    )
    worker = night_worker(db, Settings(), clock)
    handled = await worker.run_once()
    assert handled == 1
    handled = await worker.run_once()
    assert not handled
    clock.advance(timedelta(minutes=15))
    handled = await worker.run_once()
    assert handled == 2
    handled = await worker.run_once()
    assert not handled
    with psycopg.connect(psycopg_url(migrated_database.admin)) as admin:
        rows = admin.execute(
            "SELECT kind,completed_at FROM admin.jobs WHERE owner_id=%s", (OWNER,)
        ).fetchall()
        assert {r[0] for r in rows if r[1]} == {NIGHTLY, EXPIRE_QUESTIONS}
    async with db.tenant_transaction(ME) as conn:
        result = await conn.fetchrow(
            "SELECT phase,local_day FROM public.memory_nights WHERE owner_id=$1", OWNER
        )
        assert result and tuple(result) == ("done", now.date() + DAY)


async def test_neighbour_filter_precedes_limit(stores: Stores) -> None:
    repo, mem = stores.repo, stores.memory
    now = SystemClock().now()
    model = "Qwen/Qwen3-Embedding-0.6B"
    await stores.scopes.create(ME, ROOT, "project", "preserve", None, now)
    # Forty closer but confirmed neighbours must not hide an eligible peer.
    for i in range(1, 43):
        await mem.remember(
            ME,
            MemoryDraft(
                key(i),
                ROOT,
                "fact",
                f"Evidence {i}",
                trust="internal",
                provenance=origin("bot", "bot:lab"),
                tier="observed" if i in (1, 42) else "confirmed",
            ),
            now,
        )
        vector = (1.0, 0.2 if i == 1 else i / 1000) + (0.0,) * 1022
        await mem.store_embedding(ME, key(i), Embedding(model, vector), now)
    await repo.step(ME, Night(OWNER, now.date()), now, decide, model)
    assert (await mem.get(ME, key(42))).superseded_by == key(1)


@pytest.mark.integration
async def test_episode_support_question_expiry_and_archival(nightly_db: Database) -> None:
    db = nightly_db
    clock = SystemClock()
    now = clock.now()
    night = Night(OWNER, now.date())
    events = PostgresEventLog(db, clock)
    await PostgresScopeStore(db, events).create(ME, ROOT, "project", "ledger", None, now)
    repo = PostgresNightStore(db, events, UUID7Source(clock))
    mem = PostgresMemoryStore(db, events)
    episodes = PostgresEpisodeStore(db, events)
    async with db.tenant_transaction(ME) as conn:
        for i in (1, 2):
            await conn.execute(
                """INSERT INTO public.episodes
                (id,owner_kind,owner_id,scope_id,source_kind,source_id,started_at,ended_at,title,
                summary,message_ids,trust,provenance,created_at,updated_at)
                VALUES ($1,'user',$2,$3,'run',$4,$5,$5,'Plan','Report','{}'::uuid[],'internal','{}'::jsonb,$5,$5)""",
                key(40 + i),
                OWNER,
                ROOT,
                key(50 + i),
                now - (366 - i) * DAY,
            )
    for i in (1, 2, 3):
        item = await mem.remember(
            ME,
            MemoryDraft(
                key(i),
                ROOT,
                "fact",
                f"Support {i}",
                tier="tentative",
                provenance=origin("bot", "bot:lab"),
            ),
            now,
        )
        async with db.tenant_transaction(ME) as conn:
            for n in (1, 2):
                await append_lineage(
                    conn,
                    key(100 + i * 10 + n),
                    item,
                    "reinforce",
                    snapshot(item),
                    snapshot(item),
                    {"kind": "writer"},
                    now,
                    episode_id=key(41 if i == 2 else 40 + n),
                )
            if i != 2:
                await conn.execute(
                    """INSERT INTO public.memory_questions
                    (owner_kind,owner_id,id,existing_memory_id,reason,original_text,proposal,created_at)
                    VALUES ('user',$1,$2,$3,'Check','Text','{}',$4)""",
                    OWNER,
                    key(60 + i),
                    key(i),
                    now - (14 if i == 1 else 13) * DAY,
                )
    expired = await repo.expire_questions(ME, night, now)
    assert expired == 1
    expired = await repo.expire_questions(ME, night, now)
    assert expired == 0
    done = await repo.step(ME, night, now, decide, MODEL)
    assert not done
    resumed = PostgresNightStore(db, events, UUID7Source(clock))
    done = await resumed.step(ME, night, now, decide, MODEL)
    assert done
    assert (await mem.get(ME, key(1))).tier == "observed"
    assert (await mem.get(ME, key(2))).tier == "tentative"
    assert (await mem.get(ME, key(3))).tier == "tentative"
    assert await episodes.get(ME, key(41)) is None
    assert (await episodes.get(ME, key(41), include_archived=True)).status == "archived"
    assert (await episodes.get(ME, key(42))).status == "active"
    queue = PostgresJobQueue(db, kinds=(EMBED_MEMORY,))
    tasks = await queue.claim("background", 10, 30, now)
    assert {job.payload.get("episode_id") for job in tasks if "episode_id" in job.payload} == {
        str(key(41)),
        str(key(42)),
    }
    assert len(tasks) == 5


@pytest.mark.integration
async def test_failed_page_rolls_back_changes_lineage_jobs_and_cursor(nightly_db: Database) -> None:
    db = nightly_db
    clock = SystemClock()
    now = clock.now()
    night = Night(OWNER, now.date())
    events = PostgresEventLog(db, clock)
    mem = PostgresMemoryStore(db, events)
    await PostgresScopeStore(db, events).create(ME, ROOT, "project", "retry", None, now)
    for i in (1, 2):
        await mem.remember(
            ME,
            MemoryDraft(
                key(i),
                ROOT,
                "fact",
                f"Aged item {i}",
                tier="observed",
                provenance=origin("bot", "bot:lab"),
            ),
            now - 181 * DAY,
        )
    # Deliberately collide on the second lineage insert after queuing re-embedding.
    failing = PostgresNightStore(db, events, lambda: key(700))
    with pytest.raises(asyncpg.UniqueViolationError):
        await failing.step(ME, night, now, decide, MODEL)
    async with db.tenant_transaction(ME) as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.memory_nights WHERE owner_id=$1", OWNER
            )
            == 0
        )
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.memory_lineage WHERE owner_id=$1 AND op='archive'",
                OWNER,
            )
            == 0
        )
    assert (await mem.get(ME, key(1))).status == "active"
    assert (await mem.get(ME, key(2))).version == 1
    queue = PostgresJobQueue(db, kinds=(EMBED_MEMORY,))
    claimed = await queue.claim("background", 10, 30, now)
    assert not claimed
    fresh = PostgresNightStore(db, events, UUID7Source(clock))
    done = await fresh.step(ME, night, now, decide, MODEL)
    assert not done
    done = await PostgresNightStore(db, events, UUID7Source(clock)).step(
        ME, night, now, decide, MODEL
    )
    assert done
    assert (await mem.get(ME, key(1))).status == "archived"
    assert (await mem.get(ME, key(2))).version == 2
    claimed = await queue.claim("background", 10, 30, now)
    assert len(claimed) == 2
