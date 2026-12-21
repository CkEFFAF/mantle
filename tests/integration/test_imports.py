"""Tenant isolation, sample/confirm, retries, read-only attribution and reversible imports."""

import asyncio
import hashlib
import io
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_octopus_export import legacy_source as legacy_source

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.ids import UUID7Source
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.importer.octopus import export_octopus
from mantle.runtime.model import LocalModelUnavailable, ModelCall, ModelPiece, ModelReply
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.imports import PostgresImportStore
from mantle.substrate.imports_fakes import InMemoryImportStore
from mantle.substrate.imports_protocol import (
    Entity,
    Fact,
    ImportJob,
    ImportNotFound,
    ImportStats,
    ImportStore,
    InvalidTransition,
    MappingOptions,
    Prepared,
    Preview,
    ReviewKey,
    ReviewRequest,
)
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import AccessFilter
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.worker import import_worker

ME = TenantContext(OWNER)
OTHER = TenantContext(STRANGER)
ROOT = f"user:{OWNER}"
JOB = UUID(int=99101)
CLOCK = SystemClock()


@pytest.fixture
async def import_database(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.import_jobs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.memory_items WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.episodes WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> ImportStore:
    if request.param == "fake":
        return InMemoryImportStore(InMemoryJobQueue())
    db = request.getfixturevalue("import_database")
    return PostgresImportStore(db, PostgresEventLog(db, CLOCK), UUID7Source())


async def test_import_contract(store: ImportStore) -> None:
    now = CLOCK.now()
    a, b = await asyncio.gather(
        *(store.create(ME, UUID(int=n), "a" * 64, now) for n in (99101, 99102))
    )
    assert a == b and len(await store.recent(ME)) == 1
    key = a.id
    assert not await store.recent(OTHER)
    other = await store.create(OTHER, UUID(int=99103), "a" * 64, now)
    assert other.id != key
    preview = Preview(
        recipe="claude",
        totals=ImportStats(),
        projects=["project"],
        sample=[],
        first=None,
        last=None,
        estimated_seconds=1,
    )
    for denied in (
        store.get(OTHER, key),
        store.parsed(OTHER, key, 1, preview, now),
        store.change(OTHER, key, 1, "cancel", None, now),
        store.apply(OTHER, key, 1, [], 0, True, now),
        store.fail(OTHER, key, 1, "invalid_format", now),
        store.undo_batch(OTHER, key, 1, now),
    ):
        with pytest.raises(ImportNotFound):
            await denied
    with pytest.raises(InvalidTransition):
        await store.change(ME, key, 1, "confirm", None, now)
    await store.parsed(ME, key, 1, preview, now)
    with pytest.raises(ImportNotFound):
        await store.change(
            ME,
            key,
            2,
            "confirm",
            MappingOptions(projects={"project": f"user:{STRANGER}/project:test"}),
            now,
        )
    results = await asyncio.gather(
        *(store.change(ME, key, 2, "sample", None, now) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(result, ImportJob) for result in results) == 1
    assert sum(isinstance(result, InvalidTransition) for result in results) == 1
    await store.apply(ME, key, 3, [], 10, True, now)
    with pytest.raises(InvalidTransition):
        await store.apply(ME, key, 3, [], 10, True, now)
    with pytest.raises(InvalidTransition):
        await store.change(ME, key, 4, "confirm", MappingOptions(exclude=["other"]), now)
    full = await store.change(ME, key, 4, "confirm", None, now)
    assert full.status == "importing" and (await store.get(ME, key)).offset == 10
    cancelled = await store.change(ME, key, 5, "cancel", None, now)
    assert cancelled.status == "cancelled" and cancelled.preview is None
    with pytest.raises(InvalidTransition):
        await store.apply(ME, key, 5, [], 11, True, now)
    await store.change(ME, key, 6, "undo", None, now)
    await store.change(ME, key, 7, "undo", None, now)
    with pytest.raises(InvalidTransition):
        await store.undo_batch(ME, key, 7, now)
    await store.fail(ME, key, 8, "undo_failed", now)
    failed = (await store.get(ME, key)).job
    assert failed.status == "failed" and failed.error_code == "undo_failed"
    assert (await store.create(ME, UUID(int=99106), "a" * 64, now)).id == key
    await store.change(ME, key, 9, "undo", None, now)
    await store.undo_batch(ME, key, 10, now)
    assert (await store.get(ME, key)).job.status == "undone"
    await store.fail(OTHER, other.id, 1, "invalid_format", now)
    assert (await store.get(OTHER, other.id)).job.status == "failed"


def exported() -> bytes:
    stream = io.BytesIO()
    with ZipFile(stream, "w") as export:
        export.writestr(
            "conversations.json",
            json.dumps(
                [
                    {
                        "uuid": f"c{i}",
                        "project_uuid": "lab",
                        "name": f"Test {i}",
                        "created_at": "2025-05-02T10:00:00Z",
                        "chat_messages": [
                            {
                                "uuid": f"user-{i}",
                                "sender": "human",
                                "text": "I prefer the Nebula dataset." if i == 0 else f"Hello {i}",
                            },
                            {
                                "uuid": f"bot-{i}",
                                "sender": "assistant",
                                "text": "I prefer an unrelated fabricated result.",
                            },
                        ],
                    }
                    for i in range(22)
                ]
            ),
        )
        export.writestr(
            "projects.json",
            json.dumps([{"uuid": "lab", "docs": [{"uuid": "doc", "text": "Evidence note"}]}]),
        )
    return stream.getvalue()


@dataclass
class ImportBrowser:
    client: AsyncClient
    other: AsyncClient
    login: Callable[[AsyncClient, UUID], Awaitable[dict[str, str]]]
    drain: Callable[[], Awaitable[None]]
    password: str
    config: Settings


@pytest.fixture
async def import_browser(
    import_database: Database, migrated_database: DatabaseUrls, tmp_path: Path
) -> AsyncIterator[ImportBrowser]:
    db = import_database
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, CLOCK)
    origin = "https://imports.example.test"
    config = Settings(
        database_url=SecretStr(migrated_database.app),
        database_pool_min_size=1,
        database_pool_max_size=4,
        features=frozenset({"m1", "m2", "m3"}),
        secrets_dir=secrets,
        storage_path=tmp_path / "storage",
        public_url=origin,
        password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
    )
    app = create_app(config)
    transport = ASGITransport(app=app, client=("192.0.2.241", 12345))
    auth = PostgresAuthStore(db)
    worker = import_worker(db, config, CLOCK)
    password = "synthetic research import test"

    async def login(client: AsyncClient, uid: UUID) -> dict[str, str]:
        account = await auth.user_by_id(uid)
        assert account is not None
        digest = await app.state.password_hasher.hash_new(
            password, username=account.username, email=account.email
        )
        await auth.update_user(uid, {"password_hash": digest})
        response = await client.post(
            "/v1/auth/login", json={"login": account.username, "password": password}
        )
        assert response.status_code == 200
        return {CSRF_HEADER: response.json()["csrf_token"]}

    async def drain() -> None:
        for _ in range(20):
            if not await worker.run_once():
                return
        pytest.fail("Import queue did not drain")

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=origin) as client,
        AsyncClient(transport=transport, base_url=origin) as other,
    ):
        # The gateway opens a separate pool in the background during lifespan startup.
        async with asyncio.timeout(10):
            while await app.state.databases.get() is None:
                await asyncio.sleep(0.01)
        yield ImportBrowser(client, other, login, drain, password, config)


@pytest.mark.integration
async def test_http_import_pipeline(
    import_database: Database, import_browser: ImportBrowser
) -> None:
    db = import_database
    client, other = import_browser.client, import_browser.other
    config, password = import_browser.config, import_browser.password
    login, drain = import_browser.login, import_browser.drain
    project = await PostgresScopeStore(db, PostgresEventLog(db, CLOCK)).create(
        ME, ROOT, "project", "study", None, CLOCK.now()
    )
    path = "/v1/imports"
    files = {"file": ("history.zip", exported(), "application/zip")}
    assert (await client.get(path)).status_code == 401
    anonymous = await client.post(path, files=files)
    assert anonymous.status_code == 401
    headers = await login(client, OWNER)
    stranger = await login(other, STRANGER)
    blocked = await client.post(path, files=files, headers=headers)
    assert blocked.status_code == 401 and blocked.json()["error"]["code"] == "step_up_required"
    step = await client.post("/v1/auth/step-up", json={"password": password}, headers=headers)
    assert step.status_code == 204, step.text
    headers = {CSRF_HEADER: step.headers[CSRF_HEADER]}
    denied = await client.post(path, files=files)
    assert denied.status_code == 403
    bad = await client.post(path, files={"other": ("archive", b"x")}, headers=headers)
    assert bad.status_code == 422
    started = await client.post(path, files=files, headers=headers)
    assert started.status_code == 201, started.text
    job = started.json()["job"]
    url = path + "/" + job["id"]
    assert job["status"] == "uploaded" and not started.json()["duplicate"]
    duplicate = await client.post(path, files=files, headers=headers)
    assert duplicate.json()["duplicate"] and duplicate.json()["job"]["id"] == job["id"]
    assert (await other.get(url)).status_code == 404 and (await other.get(path)).json() == []
    for action in ("sample", "confirm"):
        foreign = await other.post(url + "/" + action, headers=stranger, json={"version": 1})
        assert foreign.status_code == 404
    cancel = await other.post(url + "/cancel?version=1", headers=stranger)
    undo = await other.delete(url + "/data?version=1", headers=stranger)
    assert cancel.status_code == undo.status_code == 404
    await drain()
    result = await client.get(url)
    assert result.headers["cache-control"] == "no-store"
    info = result.json()
    assert info["status"] == "preview", info
    assert "source_path" not in info and "source_sha256" not in info
    assert len(info["preview"]["sample"]) == 20
    assert info["preview"]["totals"]["messages"] == 44
    options = {"projects": {"lab": project.id}, "exclude": ["c21"]}
    invalid = await client.post(
        url + "/sample",
        json={
            "version": info["version"],
            "since": "2020-01-01T00:00:00Z",
            "until": "2019-01-01T00:00:00Z",
        },
        headers=headers,
    )
    assert invalid.status_code == 422
    run = await client.post(
        url + "/sample", json={"version": info["version"], **options}, headers=headers
    )
    assert run.status_code == 202, run.text
    await drain()
    info = (await client.get(url)).json()
    assert info["status"] == "preview" and info["stats"]["conversations"] == 20, info
    confirm = await client.post(
        url + "/confirm", json={"version": info["version"], **options}, headers=headers
    )
    assert confirm.status_code == 202, confirm.text
    stale = await client.post(
        url + "/confirm", json={"version": info["version"], **options}, headers=headers
    )
    assert stale.status_code == 409
    await drain()
    info = (await client.get(url)).json()
    assert info["status"] == "done" and info["stats"]["conversations"] == 21, info
    assert info["stats"]["messages"] == 42 and info["stats"]["documents"] == 1
    assert info["stats"]["memories"] == 1 and info["stats"]["episodes"] == 21
    assert not list((config.storage_path / "imports").iterdir())
    async with db.tenant_transaction(ME) as conn:
        memory = await conn.fetchrow("SELECT * FROM public.memory_items WHERE owner_id=$1", OWNER)
        assert memory and memory["content"] == "I prefer the Nebula dataset."
        assert memory["tier"] == "tentative" and memory["scope_id"] == project.id
        assert memory["episode_id"] is not None
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.memory_questions WHERE owner_id=$1", OWNER
            )
            == 0
        )
        thread = await conn.fetchrow(
            "SELECT * FROM public.conversations WHERE owner_id=$1 LIMIT 1", OWNER
        )
        assert thread and thread["archived_at"] and not thread["bot_ids"]
        assert await conn.fetchval("SELECT count(*) FROM public.bots WHERE owner_id=$1", OWNER) == 0
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.messages WHERE owner_id=$1 AND trust='untrusted' AND routed_at IS NOT NULL",
                OWNER,
            )
            == 42
        )
    ledger = PostgresMemoryAccessLog(db)
    write_filter = AccessFilter(memory_id=memory["id"], op="write")
    (created,) = await ledger.page(ME, write_filter)
    assert created.actor.id == OWNER and created.scope_id == project.id
    assert await ledger.page(OTHER, write_filter) == []
    async with db.tenant_transaction(OTHER) as conn:
        assert (
            await conn.fetchval("SELECT count(*) FROM public.import_jobs WHERE owner_id=$1", OWNER)
            == 0
        )
    # Imported history participates in actual search and has inspectable evidence.
    results = await client.get("/v1/episodes", params={"scope": project.id, "q": "Nebula"})
    assert results.status_code == 200 and len(results.json()["items"]) == 1, results.text
    hit = results.json()["items"][0]
    assert hit["source_kind"] == "import"
    evidence_path = f"/v1/episodes/{hit['id']}"
    detail = await client.get(evidence_path)
    assert detail.status_code == 200 and len(detail.json()["messages"]) == 2, detail.text
    assert all(message["trust"] == "untrusted" for message in detail.json()["messages"])
    assert (await other.get(evidence_path)).status_code == 404
    recalled = await client.post(
        "/v1/memory/recall", json={"scopes": [project.id], "query": "Nebula"}, headers=headers
    )
    assert recalled.status_code == 200 and len(recalled.json()) == 1, recalled.text
    assert recalled.json()[0]["memory"]["id"] == str(memory["id"])

    # A different archive corroborates the same preference in the same project.
    bundle = (
        b'{"format":"mantle-import/v1","recipe":"octopus"}\n'
        b'{"type":"memory","original_id":"m1","project":"lab","text":"I prefer the Nebula dataset."}\n'
    )
    second = await client.post(
        path, files={"file": ("history.jsonl", bundle, "application/x-ndjson")}, headers=headers
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["job"]["id"]
    second_url = f"{path}/{second_id}"
    await drain()
    preview = (await client.get(second_url)).json()
    assert preview["status"] == "preview", preview
    confirmed = await client.post(
        second_url + "/confirm",
        headers=headers,
        json={"version": preview["version"], "projects": options["projects"]},
    )
    assert confirmed.status_code == 202, confirmed.text
    await drain()
    finished = (await client.get(second_url)).json()
    assert finished["status"] == "done" and finished["stats"]["memories"] == 0, finished
    assert await ledger.page(ME, write_filter) == [created]
    async with db.tenant_transaction(ME) as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.import_memory_sources WHERE owner_id=$1 AND memory_id=$2",
                OWNER,
                memory["id"],
            )
            == 2
        )
    writer = PostgresMemoryWriterStore(db, PostgresEventLog(db, CLOCK), UUID7Source())
    assert await writer.undo(ME, UUID(job["id"]), CLOCK.now(), target="import") == "conflict"
    undo = await client.delete(url + "/data", params={"version": info["version"]}, headers=headers)
    assert undo.status_code == 202, undo.text
    await drain()
    assert (await client.get(url)).json()["status"] == "undone"
    assert (await client.get(evidence_path)).status_code == 404
    async with db.tenant_transaction(ME) as conn:
        survivor = await conn.fetchrow(
            "SELECT * FROM public.memory_items WHERE owner_id=$1 AND id=$2", OWNER, memory["id"]
        )
        assert survivor and survivor["provenance"]["import_job_id"] == second_id
        assert survivor["episode_id"] is None
        actors = await conn.fetch(
            "SELECT actor FROM public.memory_lineage WHERE owner_id=$1 AND memory_id=$2",
            OWNER,
            memory["id"],
        )
        assert [row["actor"]["import_job_id"] for row in actors] == [second_id]
    (reassigned,) = await ledger.page(ME, AccessFilter(memory_id=memory["id"], op="edit"))
    assert reassigned.actor.id == OWNER and reassigned.scope_id == project.id
    removed = await client.delete(
        second_url + "/data", params={"version": finished["version"]}, headers=headers
    )
    assert removed.status_code == 202, removed.text
    await drain()
    assert (await client.get(second_url)).json()["status"] == "undone"
    (forgotten,) = await ledger.page(ME, AccessFilter(memory_id=memory["id"], op="forget"))
    assert forgotten.actor.id == OWNER and forgotten.scope_id == project.id
    async with db.tenant_transaction(ME) as conn:
        for query in (
            "SELECT count(*) FROM public.conversations WHERE owner_id=$1",
            "SELECT count(*) FROM public.messages WHERE owner_id=$1",
            "SELECT count(*) FROM public.memory_items WHERE owner_id=$1",
            "SELECT count(*) FROM public.memory_lineage WHERE owner_id=$1",
            "SELECT count(*) FROM public.episodes WHERE owner_id=$1",
            "SELECT count(*) FROM public.records WHERE owner_id=$1 AND type='note'",
        ):
            assert await conn.fetchval(query, OWNER) == 0

    # After a full undo a byte-identical upload is allowed. A later manual edit
    # must survive removing the original import, without the original snapshot.
    again = await client.post(path, files=files, headers=headers)
    assert not again.json()["duplicate"]
    again_url = f"{path}/{again.json()['job']['id']}"
    await drain()
    draft = (await client.get(again_url)).json()
    response = await client.post(
        again_url + "/confirm", json={"version": draft["version"]}, headers=headers
    )
    assert response.status_code == 202
    await drain()
    complete = (await client.get(again_url)).json()
    assert complete["status"] == "done"
    async with db.tenant_transaction(ME) as conn:
        original = await conn.fetchrow(
            "SELECT id,version FROM public.memory_items WHERE owner_id=$1", OWNER
        )
        note = await conn.fetchrow(
            "SELECT id,version FROM public.records WHERE owner_id=$1 AND type='note'", OWNER
        )
        assert original and note
        # No physical deletes outside a job in the undo phase.
        for statement in (
            "DELETE FROM public.memory_items WHERE owner_id=$1",
            "DELETE FROM public.messages WHERE owner_id=$1",
            "DELETE FROM public.conversations WHERE owner_id=$1",
            "DELETE FROM public.memory_lineage WHERE owner_id=$1",
            "DELETE FROM public.record_versions WHERE owner_id=$1",
        ):
            assert await conn.execute(statement, OWNER) == "DELETE 0"
    edited = await client.patch(
        f"/v1/memory/{original['id']}",
        json={"version": original["version"], "content": "Use the corrected dataset."},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    edited_doc = await client.patch(
        f"/v1/records/{note['id']}",
        json={"version": note["version"], "body": {"text": "Corrected note"}},
        headers=headers,
    )
    assert edited_doc.status_code == 200, edited_doc.text
    undo = await client.delete(
        again_url + "/data", params={"version": complete["version"]}, headers=headers
    )
    assert undo.status_code == 202
    await drain()
    assert (await client.get(again_url)).json()["status"] == "undone"
    async with db.tenant_transaction(ME) as conn:
        assert (
            await conn.fetchval("SELECT content FROM public.memory_items WHERE owner_id=$1", OWNER)
            == "Use the corrected dataset."
        )
        assert (
            await conn.fetchval(
                "SELECT body->>'text' FROM public.records WHERE owner_id=$1 AND id=$2",
                OWNER,
                note["id"],
            )
            == "Corrected note"
        )
        for sql in (
            "SELECT count(*) FROM public.memory_lineage WHERE owner_id=$1 AND (before->'provenance' ? 'import_job_id' OR after->'provenance' ? 'import_job_id')",
            "SELECT count(*) FROM public.record_versions WHERE owner_id=$1 AND provenance ? 'import_job_id'",
            "SELECT count(*) FROM public.import_memory_sources WHERE owner_id=$1",
        ):
            assert await conn.fetchval(sql, OWNER) == 0


@pytest.mark.integration
async def test_chatgpt_history_reaches_native_task(
    import_database: Database, import_browser: ImportBrowser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """m30 journey 5. Only the final model response is simulated."""
    db = import_database
    client = import_browser.client
    headers = await import_browser.login(client, OWNER)
    step = await client.post(
        "/v1/auth/step-up", json={"password": import_browser.password}, headers=headers
    )
    assert step.status_code == 204
    headers = {CSRF_HEADER: step.headers[CSRF_HEADER]}
    saved = "I prefer a Vega summary with three examples."
    source = io.BytesIO()
    with ZipFile(source, "w") as export:
        export.writestr(
            "conversations.json",
            json.dumps(
                [
                    {
                        "id": "vega",
                        "title": "Vega",
                        "current_node": "a",
                        "mapping": {
                            "u": {
                                "message": {
                                    "author": {"role": "user"},
                                    "content": {"parts": [saved]},
                                }
                            },
                            "a": {
                                "parent": "u",
                                "message": {
                                    "author": {"role": "assistant"},
                                    "content": {"parts": ["I prefer a fabricated answer."]},
                                },
                            },
                        },
                    }
                ]
            ),
        )
    upload = await client.post(
        "/v1/imports", files={"file": ("history.zip", source.getvalue())}, headers=headers
    )
    assert upload.status_code == 201
    uri = "/v1/imports/" + upload.json()["job"]["id"]
    await import_browser.drain()
    preview = (await client.get(uri)).json()
    assert preview["preview"]["recipe"] == "chatgpt"
    start = await client.post(
        uri + "/confirm", json={"version": preview["version"]}, headers=headers
    )
    assert start.status_code == 202
    await import_browser.drain()
    assert (await client.get(uri)).json()["stats"]["memories"] == 1
    bot_id = UUID(int=99144)
    await PostgresBotStore(db, PostgresEventLog(db, CLOCK)).create(
        ME,
        BotDraft(
            bot_id, "vega", "Vega", "#345678", replace(sample_template(), tools=["memory.recall"])
        ),
        CLOCK.now(),
    )
    calls: asyncio.Queue[ModelCall] = asyncio.Queue()

    async def stream(
        _caller: RouterCaller, tenant: TenantContext, call: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        if call.profile != "chat":
            raise LocalModelUnavailable
        assert tenant.user_id == OWNER
        calls.put_nowait(call)
        answer = (
            "Three examples." if any(saved in msg.content for msg in call.messages) else "Unknown."
        )
        yield ModelPiece("done", reply=ModelReply(answer, (), "test"))

    monkeypatch.setattr(RouterCaller, "stream", stream)
    task = await client.post(
        "/v1/tasks",
        json={"bot_id": str(bot_id), "title": "Vega"},
        headers={**headers, "Idempotency-Key": str(UUID(int=99145))},
    )
    assert task.status_code == 201, task.text
    async with asyncio.timeout(10):
        call = await calls.get()
        context = "\n".join(msg.content for msg in call.messages)
        assert saved in context and '<external source="memory:' in context
        trace = await client.get(f"/v1/runs/{call.run_id}/context")
        assert trace.status_code == 200 and trace.json()["blocks"]
        assert saved not in trace.text
        while True:
            async with db.tenant_transaction(ME) as conn:
                run = await conn.fetchrow(
                    "SELECT status,summary,tainted_by FROM public.runs WHERE owner_id=$1 AND id=$2",
                    OWNER,
                    call.run_id,
                )
            if run is not None and run["status"] == "done":
                assert run["summary"] == "Three examples."
                assert any(value.startswith("memory:") for value in run["tainted_by"])
                break
            await asyncio.sleep(0.05)


async def test_review_is_scoped_to_completed_import(store: ImportStore) -> None:
    now = CLOCK.now()
    digest = "a" * 64
    original = "atom-" + "b" * 64
    text = "A new note"
    req = ReviewRequest(
        source_sha256=digest,
        candidates=[
            ReviewKey(
                original_id=original, content_sha256=hashlib.sha256(text.encode()).hexdigest()
            )
        ],
    )
    job = await store.create(ME, JOB, digest, now)
    with pytest.raises(ImportNotFound):
        await store.review(OTHER, job.id, req, now)
    with pytest.raises(InvalidTransition):
        await store.review(ME, job.id, req, now)
    preview = Preview(
        recipe="octopus",
        totals=ImportStats(memories=1),
        projects=[],
        sample=[],
        first=now,
        last=now,
        estimated_seconds=1,
    )
    await store.parsed(ME, job.id, job.version, preview, now)
    full = await store.change(ME, job.id, 2, "confirm", None, now)
    item = Entity(
        kind="memory", original_id=original, title="test", text=text, at=now, fact_kind="fact"
    )
    await store.apply(
        ME,
        job.id,
        full.version,
        [Prepared(item, facts=(Fact("fact", text, now, original),))],
        1,
        True,
        now,
    )
    (row,) = await store.review(ME, job.id, req, now)
    assert row.content == text and row.original_id == original and row.version >= 1
    assert await store.review(ME, job.id, req, now) == [row]
    with pytest.raises(ImportNotFound):
        await store.review(OTHER, job.id, req, now)
    with pytest.raises(InvalidTransition):
        await store.review(ME, job.id, req.model_copy(update={"source_sha256": "b" * 64}), now)
    with pytest.raises(InvalidTransition):
        await store.review(
            ME, job.id, req.model_copy(update={"candidates": req.candidates * 2}), now
        )
    assert not await store.review(
        ME,
        job.id,
        ReviewRequest(
            source_sha256=digest,
            candidates=[ReviewKey(original_id=original, content_sha256="c" * 64)],
        ),
        now,
    )
    await store.change(ME, job.id, 4, "undo", None, now)
    with pytest.raises(InvalidTransition):
        await store.review(ME, job.id, req, now)


@pytest.mark.integration
async def test_octopus_migration_rehearsal(
    import_database: Database,
    import_browser: ImportBrowser,
    legacy_source: list[str],
    tmp_path: Path,
) -> None:
    """Exercise the real exporter, preview, sample, full write, review, and undo."""
    output, report = tmp_path / "from-old.jsonl", tmp_path / "review.json"
    export_octopus("primary", 7, output, memory_source="shared", report=report)
    assert legacy_source == ["primary"]
    source = json.loads(report.read_bytes())
    lookup = {
        "source_sha256": source["source_sha256"],
        "candidates": [
            {"original_id": x["original_id"], "content_sha256": x["content_sha256"]}
            for x in source["manual"]
        ],
    }
    client, other = import_browser.client, import_browser.other
    drain = import_browser.drain
    root = "/v1/imports"
    route = "/octopus-review"
    assert (await client.post(f"{root}/{JOB}{route}", json=lookup)).status_code == 401
    headers = await import_browser.login(client, OWNER)
    stranger = await import_browser.login(other, STRANGER)
    step = await client.post(
        "/v1/auth/step-up", json={"password": import_browser.password}, headers=headers
    )
    assert step.status_code == 204
    headers = {CSRF_HEADER: step.headers[CSRF_HEADER]}
    files = {"file": ("old.jsonl", output.read_bytes(), "application/x-ndjson")}
    started = await client.post(root, files=files, headers=headers)
    assert started.status_code == 201
    url = f"{root}/{started.json()['job']['id']}"
    await drain()
    preview = (await client.get(url)).json()
    totals = preview["preview"]["totals"]
    assert all(
        totals[k] == source[k] for k in ("messages", "conversations", "documents", "memories")
    )
    assert not totals["skipped"]
    assert (await client.post(url + route, json=lookup, headers=headers)).status_code == 409
    sample = await client.post(
        url + "/sample", json={"version": preview["version"]}, headers=headers
    )
    assert sample.status_code == 202
    await drain()
    paused = (await client.get(url)).json()
    assert paused["status"] == "preview" and paused["stats"]["conversations"] == 1
    assert paused["stats"]["documents"] == 0
    assert (
        await client.post(url + "/confirm", json={"version": paused["version"]}, headers=headers)
    ).status_code == 202
    await drain()
    done = (await client.get(url)).json()
    assert done["status"] == "done" and done["stats"]["messages"] == 2
    assert done["stats"]["documents"] == 4 and done["stats"]["episodes"] == 1
    assert (await client.post(root, files=files, headers=headers)).json()["duplicate"]
    assert (await client.post(url + route, json=lookup)).status_code == 403
    assert (await other.post(url + route, json=lookup, headers=stranger)).status_code == 404
    bad = {**lookup, "source_sha256": "0" * 64}
    assert (await client.post(url + route, json=bad, headers=headers)).status_code == 409
    too_many = {**lookup, "candidates": lookup["candidates"] * 11}
    assert (await client.post(url + route, json=too_many, headers=headers)).status_code == 422
    forged = {**lookup, "confirmed": True}
    assert (await client.post(url + route, json=forged, headers=headers)).status_code == 422
    response = await client.post(url + route, json=lookup, headers=headers)
    assert response.status_code == 200, response.text
    matches = response.json()
    assert {row["content"] for row in matches} == {"I prefer weekly notes.", "Use metric units."}
    ledger = PostgresMemoryAccessLog(import_database)
    for match in matches:
        (created,) = await ledger.page(
            ME, AccessFilter(memory_id=UUID(match["memory_id"]), op="write")
        )
        assert created.actor.id == OWNER
    async with import_database.tenant_transaction(ME) as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.import_memory_sources WHERE owner_id=$1 AND episode_id IS NULL",
                OWNER,
            )
            == 8
        )
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.memory_items WHERE owner_id=$1 AND (tier<>'tentative' OR trust<>'untrusted')",
                OWNER,
            )
            == 0
        )
    first = matches[0]
    path = f"/v1/memory/{first['memory_id']}"
    choice = {"content": first["content"], "version": first["version"]}
    assert (await other.patch(path, json=choice, headers=stranger)).status_code == 404
    verified = await client.patch(path, json=choice, headers=headers)
    assert verified.status_code == 200, verified.text
    assert verified.json()["tier"] == "confirmed" and verified.json()["trust"] == "trusted"
    assert (await client.patch(path, json=choice, headers=headers)).status_code == 409
    assert (await client.post(url + route, json=lookup, headers=headers)).json() == matches[1:]
    # A new category preserves import provenance but invalidates the original review.
    second = matches[1]
    changed = await client.patch(
        f"/v1/memory/{second['memory_id']}",
        json={"kind": "procedure", "version": second["version"]},
        headers=headers,
    )
    assert changed.status_code == 200 and changed.json()["tier"] == "tentative"
    assert (await client.post(url + route, json=lookup, headers=headers)).json() == []
    undo = await client.delete(url + "/data", params={"version": done["version"]}, headers=headers)
    assert undo.status_code == 202
    await drain()
    assert (await client.get(url)).json()["status"] == "undone"
    assert (await client.post(url + route, json=lookup, headers=headers)).status_code == 409
    async with import_database.tenant_transaction(ME) as conn:
        rows = await conn.fetch("SELECT id,tier FROM public.memory_items WHERE owner_id=$1", OWNER)
        assert [(str(row["id"]), row["tier"]) for row in rows] == [
            (first["memory_id"], "confirmed")
        ]
        for statement in (
            "SELECT count(*) FROM public.import_memory_sources WHERE owner_id=$1",
            "SELECT count(*) FROM public.conversations WHERE owner_id=$1",
            "SELECT count(*) FROM public.messages WHERE owner_id=$1",
            "SELECT count(*) FROM public.episodes WHERE owner_id=$1",
            "SELECT count(*) FROM public.records WHERE owner_id=$1",
        ):
            assert (await conn.fetchval(statement, OWNER)) == 0


async def test_octopus_review_excludes_merged_preferences(store: ImportStore) -> None:
    now = CLOCK.now()
    text = "Use consistent units."
    key = "atom-" + "e" * 64
    item = Entity(kind="memory", original_id=key, title="Test", text=text, at=now)
    data = [Prepared(item, facts=(Fact("preference", text, now, key),))]
    preview = Preview(
        recipe="octopus",
        totals=ImportStats(memories=1),
        projects=[],
        sample=[],
        first=now,
        last=now,
        estimated_seconds=1,
    )
    for i in (1, 2):
        digest = str(i) * 64
        job = await store.create(ME, UUID(int=90000 + i), digest, now)
        await store.parsed(ME, job.id, 1, preview, now)
        await store.change(ME, job.id, 2, "confirm", None, now)
        await store.apply(ME, job.id, 3, data, 1, True, now)
        req = ReviewRequest(
            source_sha256=digest,
            candidates=[
                ReviewKey(original_id=key, content_sha256=hashlib.sha256(text.encode()).hexdigest())
            ],
        )
        assert len(await store.review(ME, job.id, req, now)) == (1 if i == 1 else 0)
    await store.change(ME, job.id, 4, "undo", None, now)
    while (await store.get(ME, job.id)).job.status == "undoing":
        await store.undo_batch(ME, job.id, (await store.get(ME, job.id)).job.version, now)
    with pytest.raises(InvalidTransition):
        await store.review(ME, job.id, req, now)
