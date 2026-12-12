"""Personal case privacy, real dataset lifecycle, and cursor-fenced recall probes."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.evals.personal import run_personal
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import text_blocks
from mantle.substrate.database import Database
from mantle.substrate.evaluations import PostgresEvaluationStore
from mantle.substrate.evaluations_fakes import InMemoryEvaluationStore
from mantle.substrate.evaluations_protocol import (
    BATCH_SIZE,
    EVAL_RUN,
    EvaluationMetrics,
    EvaluationSignals,
    EvaluationStore,
    nightly_job,
    repeated_statement,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.jobs_protocol import JobQueue
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import MemoryDraft, MemoryStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import ScopeStore

ME = TenantContext(OWNER)
OTHER = TenantContext(STRANGER)
ROOT = f"user:{OWNER}"
TARGET = UUID(int=87001)
RUN = UUID(int=87002)


@dataclass
class Stores:
    evaluations: EvaluationStore
    memory: MemoryStore
    queue: JobQueue
    clock: FakeClock
    scopes: ScopeStore


@pytest.fixture
async def personal_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM admin.jobs WHERE owner_id=%s",
                "DELETE FROM public.eval_runs WHERE owner_id=%s",
                "DELETE FROM public.memory_items WHERE owner_id=%s",
                "DELETE FROM public.messages WHERE owner_id=%s",
                "DELETE FROM public.conversations WHERE owner_id=%s",
            ):
                conn.execute(sql, (OWNER,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("personal_db")
        return Stores(
            PostgresEvaluationStore(db),
            PostgresMemoryStore(db, PostgresEventLog(db, clock)),
            PostgresJobQueue(db, kinds=(EVAL_RUN,)),
            clock,
            PostgresScopeStore(db, PostgresEventLog(db, clock)),
        )
    events = InMemoryEventLog(clock)
    scopes = InMemoryScopeStore(events)
    memory = InMemoryMemoryStore(events, scopes)
    queue = InMemoryJobQueue()
    return Stores(InMemoryEvaluationStore(memory, queue), memory, queue, clock, scopes)


async def test_contract_cross_owner_and_duplicate_batches(stores: Stores) -> None:
    repo, memory, queue = stores.evaluations, stores.memory, stores.queue
    now = stores.clock.now()
    assert await repo.signals(OTHER, now) == EvaluationSignals(0, 0, 0, 0, 0, None, None)
    await stores.scopes.create(ME, ROOT, "project", "charts", None, now)
    await memory.remember(ME, MemoryDraft(TARGET, ROOT, "fact", "Nebula chart labels"), now)
    empty = await repo.start(ME, RUN, now)
    foreign = await repo.add(OTHER, UUID(int=1), TARGET, "Nebula", now)
    assert not empty and not foreign
    with pytest.raises(ValueError):
        await repo.add(ME, UUID(int=1), TARGET, " ", now)
    for number in range(1, BATCH_SIZE + 2):
        inserted = await repo.add(ME, UUID(int=number), TARGET, "Nebula", now)
        assert inserted
    duplicate = await repo.add(ME, UUID(int=1), TARGET, "Nebula", now)
    assert not duplicate
    assert not await repo.cases(OTHER)
    denied = await repo.remove(OTHER, UUID(int=1))
    assert not denied
    first, second = await repo.cases(ME, limit=2)
    assert first.id.int == BATCH_SIZE + 1 and second.id.int == BATCH_SIZE
    assert (await repo.cases(ME, before=second.id, limit=1))[0].id.int == BATCH_SIZE - 1
    started = await repo.start(ME, RUN, now)
    denied = await repo.start(OTHER, RUN, now)
    assert started and not denied
    assert not await repo.runs(OTHER)
    assert await repo.page(OTHER, RUN, None) is None
    initial = await repo.page(ME, RUN, None)
    assert initial is not None and initial.more
    denied = await repo.advance(OTHER, initial, EvaluationMetrics(), now)
    assert not denied
    for _ in range(2):
        (job,) = await queue.claim("background", 1, 30, now)
        with pytest.raises(ValueError):
            await run_personal(repo, memory, job, OTHER, stores.clock)
        await asyncio.gather(
            run_personal(repo, memory, job, ME, stores.clock),
            run_personal(repo, memory, job, ME, stores.clock),
        )
        await run_personal(repo, memory, job, ME, stores.clock)
        completed = await queue.complete(job, now)
        assert completed
    replayed = await repo.advance(ME, initial, EvaluationMetrics(), now)
    assert not replayed
    (result,) = await repo.runs(ME)
    assert result.ended_at == now
    assert result.metrics == EvaluationMetrics(
        BATCH_SIZE + 1, BATCH_SIZE + 1, independent=1, independent_hits=1
    )
    current = await memory.get(ME, TARGET)
    assert current and current.use_count == 0 and current.last_used_at is None
    removed = await repo.remove(ME, UUID(int=1))
    assert removed and len(await repo.cases(ME)) == BATCH_SIZE
    boundary = nightly_job(OWNER, now).run_after
    too_early = await queue.claim("background", 2, 30, boundary - timedelta(seconds=1))
    assert too_early == []
    stores.clock.advance(boundary - now)
    (daily,) = await queue.claim("background", 2, 30, boundary)
    await run_personal(repo, memory, daily, ME, stores.clock)
    await run_personal(repo, memory, daily, ME, stores.clock)
    assert [item.trigger for item in await repo.runs(ME)] == ["nightly", "manual"]


def test_repeat_cues_require_a_statement() -> None:
    assert repeated_statement("我之前说过，会议纪要用中文。") == "会议纪要用中文"
    assert repeated_statement("As I said, always show the chart!") == "always show the chart"
    for text in (
        "你说过，会议纪要用中文。",
        "I said",
        "as i said, ok",
        "Alice said, always show the chart",
    ):
        assert repeated_statement(text) is None


@pytest.mark.integration
async def test_evaluation_http_and_atomic_case_lifecycle(
    personal_db: Database, migrated_database: DatabaseUrls, tmp_path: Path
) -> None:
    # Keep advancing the worker clock clear of the scheduled 03:00 UTC job.
    clock = FakeClock(SystemClock().now().replace(hour=12))
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    address = "https://mantle.example.test"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=3,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3"}),
            public_url=address,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.conversation_clock = app.state.memory_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.232", 12345))
    auth = PostgresAuthStore(personal_db)
    events = PostgresEventLog(personal_db, clock)
    store = PostgresMemoryStore(personal_db, events)
    await PostgresScopeStore(personal_db, events).create(
        ME, ROOT, "project", "private", None, clock.now()
    )
    statement = "Remember how to label the Nebula chart"
    await store.remember(ME, MemoryDraft(TARGET, ROOT, "fact", statement), clock.now())

    async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
        user = await auth.user_by_id(user_id)
        assert user is not None
        password = "personal evaluation synthetic password"
        digest = await app.state.password_hasher.hash_new(
            password, username=user.username, email=user.email
        )
        await auth.update_user(user_id, {"password_hash": digest})
        result = await client.post(
            "/v1/auth/login", json={"login": user.username, "password": password}
        )
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    path = "/v1/evals/cases"
    runs = "/v1/evals/runs"
    body = {"memory_id": str(TARGET), "query": "Nebula chart"}
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=address) as owner,
        AsyncClient(transport=transport, base_url=address) as other,
    ):
        # The gateway opens a separate pool in the background during lifespan startup.
        async with asyncio.timeout(10):
            while await app.state.databases.get() is None:
                await asyncio.sleep(0.01)
        assert (await owner.get(path)).status_code == 401
        assert (await owner.get(runs)).status_code == 401
        assert (await owner.get("/v1/evals/signals")).status_code == 401
        headers = await login(owner, OWNER)
        stranger = await login(other, STRANGER)
        async with personal_db.tenant_transaction(ME) as conn:
            await conn.executemany(
                """INSERT INTO public.memory_questions
                   (owner_kind,owner_id,id,existing_memory_id,reason,original_text,proposal,status,created_at)
                   VALUES ('user',$1,$2,$3,'test','original','{}','expired',$4)""",
                [
                    (OWNER, UUID(int=88000 + i), TARGET, clock.now() - timedelta(days=day))
                    for i, day in enumerate([*range(15), 35])
                ],
            )
        stats = (await owner.get("/v1/evals/signals")).json()
        assert stats["questions_median"] == 0.5 and stats["questions"] == 15
        assert (await other.get("/v1/evals/signals")).json()["questions"] == 0
        denied = await owner.post(path, json=body)
        assert denied.status_code == 403
        invalid = await owner.post(path, json={**body, "query": "  "}, headers=headers)
        assert invalid.status_code == 422
        denied = await other.post(path, json=body, headers=stranger)
        assert denied.status_code == 404
        empty = await other.post(runs, json={"suite": "personal"}, headers=stranger)
        assert empty.status_code == 409
        once = {**headers, "Idempotency-Key": str(UUID(int=87019))}
        created = await owner.post(path, json=body, headers=once)
        assert created.status_code == 201, created.text
        replay = await owner.post(path, json=body, headers=once)
        assert replay.json() == created.json()
        assert not (await other.get(path)).json()["items"]
        resource = f"{path}/{created.json()['id']}"
        response = await other.delete(resource, headers=stranger)
        assert response.status_code == 404
        listing = await owner.get(path)
        assert listing.headers["cache-control"] == "no-store"
        assert listing.json()["owner_id"] == str(OWNER)
        response = await owner.delete(resource, headers=headers)
        assert response.status_code == 204
        conversation = await owner.post(
            "/v1/conversations", json={"title": "Test"}, headers=headers
        )
        message_path = f"/v1/conversations/{conversation.json()['id']}/messages"
        message = await owner.post(
            message_path,
            json={"content": text_blocks(f"As I said, {statement}.")},
            headers={**headers, "Idempotency-Key": str(UUID(int=87020))},
        )
        assert message.status_code == 201, message.text
        (repeat,) = (await owner.get(path)).json()["items"]
        assert repeat["created_from"] == "repeat"
        conversations = PostgresConversationStore(personal_db, events)
        await conversations.edit(
            ME, UUID(message.json()["id"]), text_blocks("Changed"), "Changed", clock.now()
        )
        assert not (await owner.get(path)).json()["items"]
        another = await owner.post(
            message_path,
            json={"content": text_blocks(f"As I said, {statement}.")},
            headers={**headers, "Idempotency-Key": str(UUID(int=87021))},
        )
        assert another.status_code == 201
        assert len((await owner.get(path)).json()["items"]) == 1
        await conversations.redact(ME, UUID(another.json()["id"]), clock.now())
        assert not (await owner.get(path)).json()["items"]
        wrong = await owner.post(
            f"/v1/memory/{TARGET}/feedback", json={"signal": "wrong", "version": 1}, headers=headers
        )
        assert wrong.status_code == 200, wrong.text
        (case,) = (await owner.get(path)).json()["items"]
        assert case["created_from"] == "feedback"
        signals = await owner.get("/v1/evals/signals")
        assert signals.status_code == 200, signals.text
        assert signals.headers["cache-control"] == "no-store"
        assert signals.json()["wrong"] == 0 and signals.json()["tokens_median"] is None
        started = await owner.post(runs, json={"suite": "personal"}, headers=headers)
        assert started.status_code == 202, started.text
        queue = PostgresJobQueue(personal_db, kinds=(EVAL_RUN,))
        (job,) = await queue.claim("background", 1, 30, clock.now())
        assert (await owner.get(runs)).json()[0]["delayed"] is False
        for attempt in range(job.max_attempts):
            if attempt:
                (job,) = await queue.claim("background", 1, 30, clock.now())
            failed = await queue.fail(job, "handler_timeout", clock.now(), clock.now())
            assert failed
        assert (await queue.health(clock.now())).dead_letters >= 1
        clock.advance(timedelta(minutes=5))
        delayed = (await owner.get(runs)).json()[0]
        assert delayed["delayed"] is True and delayed["ended_at"] is None
        fresh = await owner.post(runs, json={"suite": "personal"}, headers=headers)
        assert fresh.status_code == 202 and fresh.json() != started.json()
        (retry,) = await queue.claim("background", 1, 30, clock.now())
        await run_personal(PostgresEvaluationStore(personal_db), store, retry, ME, clock)
        report = await owner.get(runs)
        assert statement not in report.text and str(TARGET) not in report.text
        assert report.json()[0]["delayed"] is False and report.json()[0]["ended_at"]
        assert report.json()[1]["delayed"] is True
        assert report.json()[0]["metrics"] == {
            "positive": 0,
            "hits": 0,
            "negative": 1,
            "false_hits": 0,
            "independent": 0,
            "independent_hits": 0,
        }
        assert (await other.get(runs)).json() == []
        line = (await owner.get(f"/v1/memory/{TARGET}")).json()["lineage"][0]["id"]
        undo = await owner.post(f"/v1/memory/lineage/{line}/undo", headers=headers)
        assert undo.status_code == 204
        assert not (await owner.get(path)).json()["items"]
        added = await owner.post(path, json=body, headers=headers)
        assert added.status_code == 201
        forget = await owner.delete(f"/v1/memory/{TARGET}", headers=headers)
        assert forget.status_code == 200
        assert not (await owner.get(path)).json()["items"]


async def test_manual_queries_count_once_across_five_batches(stores: Stores) -> None:
    now = stores.clock.now()
    repo, queue = stores.evaluations, stores.queue
    await stores.scopes.create(ME, ROOT, "project", "recall", None, now)
    body = "Chart " + " ".join(f"id{i}" for i in range(80))
    await stores.memory.remember(ME, MemoryDraft(TARGET, ROOT, "fact", body), now)
    for i in range(102):
        query = f"id{i}" if i < 100 else "   ID0  "
        added = await repo.add(ME, UUID(int=90000 + i), TARGET, query, now)
        assert added
    started = await repo.start(ME, RUN, now)
    assert started
    for _ in range(5):
        (job,) = await queue.claim("background", 1, 30, now)
        await run_personal(repo, stores.memory, job, ME, stores.clock)
        completed = await queue.complete(job, now)
        assert completed
    (result,) = await repo.runs(ME)
    assert result.ended_at == now
    assert result.metrics == EvaluationMetrics(102, 82, independent=100, independent_hits=80)
