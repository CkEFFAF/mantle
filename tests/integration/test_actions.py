"""Run the same history contract on both stores and real reversals through the M4 gateway."""

import asyncio
import json
import secrets
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID

import psycopg
import pytest
from conftest import psycopg_url
from httpx2 import AsyncClient
from pydantic import SecretBytes
from test_library import put
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users
from test_realtime_socket import users as users
from test_ref_store import LAB, LAB_ROOT, WRITER
from test_ref_store import ref_db as ref_db
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.attention.actions import History
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.files.service import Library
from mantle.gateway.device_work import bridge
from mantle.gateway.memory_writes import memory_writer_store
from mantle.runtime.protocol import DeviceView, InvokeOutcome
from mantle.substrate.action_restore import restore
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.actions_fakes import FakeActionStore
from mantle.substrate.actions_protocol import (
    Action,
    ActionConflict,
    ActionMissing,
    ActionUnavailable,
)
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import MemoryChanges, MemoryDraft
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import RecordDraft
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.refs_protocol import RefDraft
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_protocol import ScopeChanges


@pytest.fixture
def cleanup(migrated_database):
    yield
    owners = [ALICE.user_id, BOB.user_id, WRITER.user_id, *USERS]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM public.action_log WHERE owner_id=ANY(%s::uuid[])", (owners,))
        conn.execute(
            "DELETE FROM public.memory_items WHERE owner_id=ANY(%s::uuid[])", (list(USERS),)
        )
        conn.execute("DELETE FROM public.pins WHERE owner_id=ANY(%s::uuid[])", (list(USERS),))
        conn.execute("DELETE FROM public.refs WHERE owner_id=ANY(%s::uuid[])", (list(USERS),))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def history(request):
    if request.param == "postgres":
        db = request.getfixturevalue("task_db")
        request.getfixturevalue("cleanup")
        store = PostgresActionStore(db)
    else:
        store = FakeActionStore()
    return History(store, SystemClock())


async def test_private_cursor_and_single_transaction(history):
    now = history.clock.now()
    root = f"user:{ALICE.user_id}"
    row = Action(
        id=UUID(int=4101),
        target_owner_id=ALICE.user_id,
        scope_id=root + "/project:p",
        actor="bot",
        action="record.update",
        target_id=UUID(int=4102),
        before_version=1,
        after_version=2,
        undoable=True,
        created_at=now,
    )
    other = row.model_copy(update={"id": UUID(int=4103), "actor": "user", "undoable": False})
    await history.store.add(ALICE, row, {})
    await history.store.add(ALICE, other, None)
    with pytest.raises(ActionUnavailable):
        await history.store.add(ALICE, row, {})
    with pytest.raises(ActionMissing):
        await history.store.add(BOB, row, {})
    assert await history.page(BOB, None, None, None, 20) == ([], None)
    assert await history.page(ALICE, root, "bot", None, 20) == ([row], None)
    assert await history.page(ALICE, root + "/project", None, None, 20) == ([], None)
    assert await history.page(ALICE, root, None, None, 1) == (
        [other],
        f"{now.isoformat()}|{other.id}",
    )
    assert await history.page(ALICE, None, None, (now, other.id), 1) == ([row], None)
    calls = []

    async def apply(action, inverse, work):
        assert work.tenant == ALICE
        calls.append(action)

    async def conflict(action, inverse, work):
        raise ActionConflict(2, 4)

    with pytest.raises(ActionMissing):
        await history.undo(BOB, row.id, apply)
    with pytest.raises(ActionUnavailable):
        await history.undo(ALICE, other.id, apply)
    with pytest.raises(ActionConflict):
        await history.undo(ALICE, row.id, conflict)
    results = await asyncio.gather(
        *(history.undo(ALICE, row.id, apply) for _ in range(5)), return_exceptions=True
    )
    assert calls == [row]
    assert sum(isinstance(r, ActionUnavailable) for r in results) == 4
    items, _ = await history.page(ALICE, None, "bot", None, 20)
    assert items[0].undone_at is not None


@pytest.mark.integration
async def test_group_pin_revocation_and_aba(ref_db, cleanup):
    clock = SystemClock()
    ref_db.action_ids = UUID7Source(clock)
    events = PostgresEventLog(ref_db, clock)
    refs = PostgresRefStore(ref_db, events)
    writer = PostgresMemoryWriterStore(ref_db, events, ref_db.action_ids)
    history = History(PostgresActionStore(ref_db), clock)
    now = clock.now()
    key = UUID(int=4104)
    await refs.create(WRITER, RefDraft(key, LAB_ROOT, "url", "https://example.test", {}), now)
    await refs.pin(WRITER, LAB_ROOT, key, 4, now)
    (first,), _ = await history.page(WRITER, None, None, None, 10)

    async def apply(row, inverse, work):
        await restore(ref_db, WRITER, row, inverse, work, clock, writer)

    assert await history.page(TenantContext(WRITER.user_id), None, None, None, 10) == ([], None)
    with pytest.raises(ActionMissing):
        await history.undo(TenantContext(WRITER.user_id, (LAB,)), first.id, apply)
    await refs.unpin(WRITER, LAB_ROOT, key)
    await refs.pin(WRITER, LAB_ROOT, key, 4, clock.now())
    with pytest.raises(ActionConflict):
        await history.undo(WRITER, first.id, apply)
    (latest,), _ = await history.page(WRITER, None, None, None, 1)
    await history.undo(WRITER, latest.id, apply)
    assert not await refs.pins(WRITER, LAB_ROOT)


class Journal:
    def __init__(self, base, app, db, http, alice, bob):
        self.base, self.app, self.db, self.http, self.alice, self.bob = (
            base,
            app,
            db,
            http,
            alice,
            bob,
        )
        self.url = base + "/v1/actions"
        self.clock = app.state.action_clock
        self.ids = UUID7Source(self.clock)
        self.events = PostgresEventLog(db, self.clock)
        self.ctx = TenantContext(next(iter(USERS)))
        self.root = f"user:{self.ctx.user_id}"

    def headers(self, user=None):
        session = user or self.alice
        return {
            "Cookie": session.cookie,
            CSRF_HEADER: session.csrf,
            "Idempotency-Key": str(self.ids()),
        }

    async def items(self, **params):
        response = await self.http.get(self.url, headers=self.headers(), params=params)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        assert "private-value" not in response.text
        return response.json()["items"]

    async def latest(self, name):
        row = (await self.items(limit=1))[0]
        assert row["action"] == name
        assert "undo" not in row and "inverse" not in row
        return row["id"]

    async def undo(self, key, code=204, headers=None):
        response = await self.http.post(
            f"{self.url}/{key}/undo", headers=self.headers() if headers is None else headers
        )
        assert response.status_code == code, response.text
        return response

    async def step_up(self):
        response = await self.http.post(
            self.base + "/v1/auth/step-up", json={"password": PASSWORD}, headers=self.headers()
        )
        assert response.status_code == 204
        self.alice.csrf = response.headers[CSRF_HEADER]
        if cookies := response.headers.get_list("set-cookie"):
            self.alice.cookie = "; ".join(value.split(";", 1)[0] for value in cookies)


@pytest.fixture
async def journal(migrated_database, users, cleanup, tmp_path):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, app = server
        alice, bob = await _login_users(migrated_database, server, http)
        db = await app.state.databases.get()
        yield Journal(base, app, db, http, alice, bob)


@pytest.mark.integration
async def test_record_versions_auth_and_retry(journal):
    j = journal
    async with AsyncClient(trust_env=False) as anon:
        assert (await anon.get(j.url)).status_code == 401
        assert (await anon.post(f"{j.url}/{j.ids()}/undo")).status_code == 401
    for query in ({"limit": 101}, {"actor": "other"}, {"cursor": "bad"}, {"scope": "x"}):
        assert (await j.http.get(j.url, headers=j.headers(), params=query)).status_code == 422
    await j.undo("bad", 422)
    await j.undo(j.ids(), 404)
    project = (
        await j.alice.post("/v1/scopes", {"parent": j.root, "kind": "project", "slug": "notes"})
    )["id"]
    store = PostgresRecordStore(j.db, j.events)
    key, bot, run = j.ids(), j.ids(), j.ids()
    await store.create(
        j.ctx, RecordDraft(key, project, "note", {"text": "private-value"}), j.clock.now()
    )
    await store.update(
        j.ctx,
        key,
        {"text": "changed"},
        1,
        j.clock.now(),
        provenance=origin("bot", f"run:{run}", bot_id=bot),
        trust="untrusted",
    )
    (item,) = await j.items(actor="bot", scope=j.root)
    assert item["actor_id"] == str(bot) and item["run_id"] == str(run)
    action = item["id"]
    await j.undo(action, 403, {"Cookie": j.alice.cookie})
    await j.undo(action, 404, j.headers(j.bob))
    write = j.headers()
    await j.undo(action, headers=write)
    await j.undo(action, headers=write)
    await j.undo(action, 409)
    restored = await store.get(j.ctx, key)
    assert restored.body["text"] == "private-value" and restored.version == 3
    assert restored.trust == "untrusted"
    (after,) = await j.items()
    assert after["undone_at"]
    await store.update(j.ctx, key, {"text": "next"}, 3, j.clock.now())
    stale = await j.latest("record.update")
    await store.update(j.ctx, key, {"text": "later"}, 4, j.clock.now())
    reply = await j.undo(stale, 409)
    assert reply.json()["error"]["details"] == {"expected": 4, "current": 5}
    assert (await store.get(j.ctx, key)).body["text"] == "later"
    assert not (await j.items())[1]["undone_at"]
    await j.step_up()
    issued = await j.alice.post(
        "/v1/tokens",
        {
            "name": "reader",
            "expires_at": (j.clock.now() + timedelta(minutes=10)).isoformat(),
            "grants": [{"scope_pattern": j.root, "ops": ["events.read"]}],
        },
    )
    async with AsyncClient(trust_env=False) as agent:
        headers = {"Authorization": "Bearer " + issued["token"]}
        assert (await agent.get(j.url, headers=headers)).status_code == 401
        assert (await agent.post(f"{j.url}/{stale}/undo", headers=headers)).status_code == 401


@pytest.mark.integration
async def test_memory_pin_and_file_roundtrips(journal, migrated_database):
    j = journal
    saved = await j.alice.post(
        "/v1/bots", {"template": "general", "name": "Worker", "slug": "worker"}, key=j.ids()
    )
    bot = UUID(saved["id"])
    memory = PostgresMemoryStore(j.db, j.events, ids=j.ids)
    key = j.ids()
    await memory.remember(
        j.ctx,
        MemoryDraft(
            key,
            j.root,
            "fact",
            "private-value",
            authority_bot_id=bot,
            provenance=origin("bot", f"run:{j.ids()}", bot_id=bot),
        ),
        j.clock.now(),
    )
    (bot_row,) = await j.items(actor="bot")
    assert bot_row["actor_id"] == str(bot)
    await j.undo(bot_row["id"])
    assert await memory.get(j.ctx, key) is None
    mid = j.ids()
    await memory.remember(j.ctx, MemoryDraft(mid, j.root, "fact", "old"), j.clock.now())
    await memory.update(j.ctx, mid, MemoryChanges(content="new"), 1, j.clock.now())
    await j.undo(await j.latest("memory.edit"))
    assert (await memory.get(j.ctx, mid)).content == "old"
    await memory.retract(j.ctx, mid, j.clock.now())
    assert await memory.get(j.ctx, mid) is None
    await j.undo(await j.latest("memory.forget"))
    assert (await memory.get(j.ctx, mid)).content == "old"
    await memory.update(j.ctx, mid, MemoryChanges(content="again"), 5, j.clock.now())
    latest = await j.latest("memory.edit")
    writer = memory_writer_store(j.app, j.db)
    line = (await writer.lineage(j.ctx, mid))[0]
    assert await writer.undo(j.ctx, line.id, j.clock.now()) == "accepted"
    assert (await j.items())[0]["undone_at"]
    await j.undo(latest, 409)
    await memory.retract(j.ctx, mid, j.clock.now())
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "DELETE FROM public.memory_items WHERE owner_id=%s AND id=%s", (j.ctx.user_id, mid)
        )
    purged = [row for row in await j.items() if row["target_id"] == str(mid)]
    assert purged and not any(row["undoable"] for row in purged)
    assert next(row for row in purged if row["id"] == latest)["undone_at"]
    refs = PostgresRefStore(j.db, j.events)
    rid = j.ids()
    await refs.create(
        j.ctx, RefDraft(rid, j.root, "url", "https://example.test", {}), j.clock.now()
    )
    first = await refs.pin(j.ctx, j.root, rid, 2, j.clock.now())
    await refs.pin(j.ctx, j.root, rid, 8, j.clock.now())
    await j.undo(await j.latest("ref.pin"))
    assert await refs.pins(j.ctx, j.root) == [first]
    await refs.unpin(j.ctx, j.root, rid)
    await j.undo(await j.latest("ref.unpin"))
    assert await refs.pins(j.ctx, j.root) == [first]
    lib = Library(
        PostgresLibraryStore(j.db, j.clock),
        j.app.state.library_objects,
        j.app.state.library_staging,
        j.ctx,
        j.clock,
        j.ids,
        50_000_000,
    )
    original = await put(lib, "private-value.txt", b"first")
    await put(lib, "private-value.txt", b"second", item=original.id, expected=1)
    await j.undo(await j.latest("file.write"))
    revisions = await lib.versions(original.id)
    assert len(revisions) == 3 and revisions[0].blob_sha256 == revisions[-1].blob_sha256
    assert len([r for r in await j.items() if r["action"] == "file.write"]) == 1


@pytest.mark.integration
async def test_bot_secret_permissions_and_device_confirmation(journal, monkeypatch):
    j = journal
    saved = await j.alice.post(
        "/v1/bots",
        {
            "template": "general",
            "name": "Worker",
            "slug": "worker",
            "instructions": "private-value",
        },
        key=j.ids(),
    )
    key = UUID(saved["id"])
    store = PostgresBotStore(j.db, j.events)
    first = await store.get(j.ctx, key)
    await store.update(j.ctx, key, BotChanges(instructions="new"), 1, j.clock.now())
    action = await j.latest("bot.settings")
    async with j.db.tenant_transaction(j.ctx) as conn:
        sealed = await conn.fetchval(
            "SELECT undo FROM public.action_log WHERE owner_id=$1 AND id=$2",
            j.ctx.user_id,
            UUID(action),
        )
        assert set(sealed) == {"kid", "sealed"} and "private-value" not in str(sealed)
    await j.undo(action)
    assert (await store.get(j.ctx, key)).instructions == first.instructions
    await store.update(
        j.ctx, key, BotChanges(permission_mode={"preset": "ask", "rules": []}), 3, j.clock.now()
    )
    action = await j.latest("bot.settings")
    initial = j.headers()
    reply = await j.undo(action, 401, initial)
    assert reply.json()["error"]["code"] == "step_up_required"
    await j.step_up()
    await j.undo(action, headers={**j.headers(), "Idempotency-Key": initial["Idempotency-Key"]})
    assert (await store.get(j.ctx, key)).permission_mode == first.permission_mode
    device = j.ids()
    calls = []

    class Devices:
        async def owned(self, ctx, key):
            return DeviceView(device, "laptop", True, frozenset()) if key == device else None

        async def invoke(self, ctx, key, op, args, **kwargs):
            calls.append(kwargs["run_id"])
            return InvokeOutcome(True, {"exit_code": 1, "stderr_tail": "private-value"})

    j.app.dependency_overrides[bridge] = Devices
    url = f"{j.base}/v1/devices/{device}/invoke"
    body = {"op": "shell.exec", "args": {"command": "private-value", "cwd": "/private-value"}}
    assert (await j.http.post(url, json=body, headers=j.headers())).status_code == 403
    assert not calls
    response = await j.http.post(
        url, json=body, headers={**j.headers(), "X-Mantle-Confirm": "shell.exec"}
    )
    assert response.status_code == 200
    head = (await j.items())[0]
    assert head["action"] == "device.command" and head["run_id"] == str(calls[0])
    assert not head["undoable"]
    await j.undo(head["id"], 409)
    assert len(calls) == 1
    async with j.db.tenant_transaction(j.ctx) as conn:
        results = await conn.fetch(
            """SELECT payload FROM public.events WHERE owner_id=$1
            AND type='permission.decided' AND payload->>'category'='shell.exec' ORDER BY id""",
            j.ctx.user_id,
        )
        assert [r["payload"]["result"] for r in results] == ["denied", "allowed"]
        assert "private-value" not in str(results)

    async def fail(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(PostgresActionStore, "add", fail)
    unavailable = await j.http.post(
        url, json=body, headers={**j.headers(), "X-Mantle-Confirm": "shell.exec"}
    )
    assert unavailable.status_code == 503 and len(calls) == 1


@pytest.mark.integration
async def test_page_budget(journal, migrated_database):
    j = journal
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            """INSERT INTO public.action_log(owner_kind,owner_id,id,scope_id,target_owner_id,
            actor,action,target,before,after,undoable,sensitive,created_at)
            SELECT 'user',%s,lpad(to_hex(n),32,'0')::uuid,%s,%s,
            '{"kind":"user","id":null}','device.command',jsonb_build_object('id',%s::uuid),
            '{"version":0}','{"version":0}',false,false,CURRENT_TIMESTAMP FROM generate_series(1,1000) n""",
            (j.ctx.user_id, j.root, j.ctx.user_id, j.ids()),
        )
    times = []
    for _ in range(20):
        start = perf_counter()
        rows = await j.items()
        times.append((perf_counter() - start) * 1000)
        assert len(rows) == 40
    p95 = sorted(times)[18]
    budget = json.loads(
        (Path(__file__).resolve().parents[2] / "bench/budgets.json").read_text("utf8")
    )
    print(f"actions list p95 {p95:.1f}ms")
    assert p95 < budget["actions"]["list_p95_ms"]
    page = await j.http.get(j.url, headers=j.headers())
    assert (await j.items(cursor=page.json()["next_cursor"]))[0]["id"] == str(UUID(int=960))


@pytest.mark.integration
async def test_rollbacks_and_old_bot_key(journal):
    j = journal
    saved = await j.alice.post(
        "/v1/bots", {"template": "general", "name": "Before", "slug": "atomic"}, key=j.ids()
    )
    key = UUID(saved["id"])
    bots = PostgresBotStore(j.db, j.events)
    with pytest.raises(RuntimeError):
        async with j.db.unit_of_work(j.ctx) as work:
            await bots.update(
                j.ctx, key, BotChanges(name="uncommitted"), 1, j.clock.now(), work=work
            )
            raise RuntimeError
    assert await j.items() == []
    assert (await bots.get(j.ctx, key)).name == "Before"
    await bots.update(j.ctx, key, BotChanges(name="After"), 1, j.clock.now())
    action = UUID(await j.latest("bot.settings"))

    async def fail_after_restore(row, inverse, work):
        await restore(j.db, j.ctx, row, inverse, work, j.clock, memory_writer_store(j.app, j.db))
        raise RuntimeError

    with pytest.raises(RuntimeError):
        await PostgresActionStore(j.db).undo(j.ctx, action, j.clock.now(), fail_after_restore)
    assert (await bots.get(j.ctx, key)).name == "After"
    assert (await j.items())[0]["undone_at"] is None
    ring = j.db.action_keys
    async with j.db.tenant_transaction(j.ctx) as conn:
        stored = await conn.fetchrow(
            "SELECT * FROM public.action_log WHERE owner_id=$1 AND id=$2", j.ctx.user_id, action
        )
        duplicate = j.ids()
        # A copied envelope cannot be replayed under a different action id.
        await conn.execute(
            """INSERT INTO public.action_log
            (owner_kind,owner_id,id,scope_id,target_owner_id,actor,action,target,before,after,
            undo,undoable,sensitive,created_at)
            SELECT owner_kind,owner_id,$3,scope_id,target_owner_id,actor,action,target,before,after,
            undo,undoable,sensitive,created_at FROM public.action_log WHERE owner_id=$1 AND id=$2""",
            j.ctx.user_id,
            action,
            duplicate,
        )
        assert "Before" not in str(stored["undo"])
    await j.undo(duplicate, 409)
    new_key = SecretBytes(secrets.token_bytes(32))
    j.db.action_keys = KeyRing(new_key, {})
    try:
        await j.undo(action, 409)
        assert (await bots.get(j.ctx, key)).name == "After"
        j.db.action_keys = KeyRing(new_key, {"v1": ring.active})
        await j.undo(action)
    finally:
        j.db.action_keys = ring
    assert (await bots.get(j.ctx, key)).name == "Before"


@pytest.mark.integration
async def test_project_mirror_cannot_be_undone_independently(journal):
    j = journal
    scopes = PostgresScopeStore(j.db, j.events, j.ids)
    project = await scopes.create(j.ctx, j.root, "project", "design", "Before", j.clock.now())
    await scopes.update(j.ctx, project.id, ScopeChanges(title="After"), j.clock.now())
    assert not await j.items()
    async with j.db.tenant_transaction(j.ctx) as conn:
        record = await conn.fetchrow(
            "SELECT id,version FROM public.records WHERE scope_id=$1 AND type='project'", project.id
        )
    assert record["version"] == 2
    old = Action(
        id=j.ids(),
        scope_id=project.id,
        target_id=record["id"],
        target_owner_id=j.ctx.user_id,
        actor="user",
        before_version=1,
        after_version=2,
        action="record.update",
        undoable=True,
        created_at=j.clock.now(),
    )
    await PostgresActionStore(j.db).add(j.ctx, old, {})
    await j.undo(old.id, 404)
    assert (await scopes.get(j.ctx, project.id)).title == "After"
    assert (await PostgresRecordStore(j.db, j.events).get(j.ctx, record["id"])).version == 2


@pytest.mark.integration
async def test_bot_restore_rechecks_projects_devices_and_size(journal):
    j = journal
    scopes = PostgresScopeStore(j.db, j.events, j.ids)
    project = await scopes.create(j.ctx, j.root, "project", "closed", "Closed", j.clock.now())
    instructions = "甲" * 20000
    saved = await j.alice.post(
        "/v1/bots",
        {
            "template": "general",
            "name": "Targets",
            "slug": "targets",
            "instructions": instructions,
            "projects": [project.id],
        },
        key=j.ids(),
    )
    key = UUID(saved["id"])
    store = PostgresBotStore(j.db, j.events)
    path = f"{j.base}/v1/bots/{key}"
    large = await j.http.patch(
        path, headers=j.headers(), json={"version": 1, "notify": {"value": "甲" * 23000}}
    )
    assert large.status_code == 422
    await store.update(j.ctx, key, BotChanges(instructions="changed"), 1, j.clock.now())
    await j.undo(await j.latest("bot.settings"))
    assert (await store.get(j.ctx, key)).instructions == instructions
    await store.update(j.ctx, key, BotChanges(projects=()), 3, j.clock.now())
    action = await j.latest("bot.settings")
    await scopes.update(j.ctx, project.id, ScopeChanges(status="archived"), j.clock.now())
    await j.undo(action, 409)
    assert (await store.get(j.ctx, key)).projects == []
    device = j.ids()
    await store.update(
        j.ctx,
        key,
        BotChanges(
            runtime={"kind": "acp", "device_id": str(device), "agent": "test", "cwd": "/home"}
        ),
        4,
        j.clock.now(),
    )
    await store.update(j.ctx, key, BotChanges(runtime={"kind": "native"}), 5, j.clock.now())
    await j.step_up()
    await j.undo(await j.latest("bot.settings"), 409)
    assert (await store.get(j.ctx, key)).runtime == {"kind": "native"}


@pytest.mark.integration
async def test_legacy_oversized_bot_settings_are_not_copied(journal):
    j = journal
    saved = await j.alice.post(
        "/v1/bots", {"template": "general", "name": "Legacy", "slug": "legacy"}, key=j.ids()
    )
    key = UUID(saved["id"])
    store = PostgresBotStore(j.db, j.events)
    await store.update(
        j.ctx, key, BotChanges(notify={"old": "private-value" * 36000}), 1, j.clock.now()
    )
    await store.update(j.ctx, key, BotChanges(notify={}), 2, j.clock.now())
    head = (await j.items())[0]
    assert not head["undoable"]
    await j.undo(head["id"], 409)
    async with j.db.tenant_transaction(j.ctx) as conn:
        assert await conn.fetchval(
            "SELECT undo IS NULL FROM public.action_log WHERE owner_id=$1 AND id=$2",
            j.ctx.user_id,
            UUID(head["id"]),
        )
    assert (await store.get(j.ctx, key)).notify == {}
