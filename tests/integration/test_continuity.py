"""Shared contracts for immutable working copies, private links and task handoff."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError
from test_group_store import group_db as group_db
from test_layouts import (
    CHAT,
    CLOCK,
    DEVICE,
    ME,
    NOTE,
    ONE,
    OTHER,
    OWNER,
    PROJECT,
    STRANGER,
    THREE,
    TREE,
    TWO,
)
from test_layouts import layout_db as layout_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.device_pki import init_device_ca
from mantle.core.ids import UUID7Source
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.continuity import PostgresContinuityStore
from mantle.substrate.continuity_fakes import InMemoryContinuityStore
from mantle.substrate.continuity_protocol import (
    ContinuityStore,
    Draft,
    Handoff,
    Instance,
    LayoutBody,
    Missing,
    Packet,
    Reference,
    Stale,
    Template,
)
from mantle.substrate.database import Database
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresTaskStore

BUILTIN = UUID("00000000-0000-0000-0000-000000004205")
PROMPT = Draft(name="提炼要点", kind="prompt", body={"text": "请列出研究依据"})
PACKET = Packet(
    refs=[
        Reference(kind="conversation", id=CHAT),
        Reference(kind="record", id=NOTE),
        Reference(kind="selection", text="附注"),
    ],
    summary="研究背景",
    next_step="核对数据",
    to_device=DEVICE,
    layout=LayoutBody(tree=TREE, scope_id=PROJECT),
)


@pytest.fixture
async def work_db(layout_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        yield layout_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.template_instances WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.templates WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.device_handoffs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.episodes WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(statement, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> ContinuityStore:
    if request.param == "postgres":
        return PostgresContinuityStore(request.getfixturevalue("work_db"))
    s = InMemoryContinuityStore()
    s.builtins[BUILTIN] = Template(
        id=BUILTIN,
        name="进展摘要",
        kind="prompt",
        body={"text": "请总结已完成的工作、存在的风险和下一步行动。"},
        version=1,
        source="builtin",
    )
    s.layouts.devices.add((OWNER, DEVICE))
    s.layouts.scopes.add((OWNER, PROJECT))
    s.refs.update(((OWNER, "conversation", CHAT), (OWNER, "record", NOTE)))
    return s


async def test_immutable_copies_and_isolated_versions(store: ContinuityStore) -> None:
    for tenant in (ME, OTHER):
        assert (await store.get(tenant, BUILTIN)).source == "builtin"
        with pytest.raises(Missing):
            await store.delete(tenant, BUILTIN, 1)
        with pytest.raises(Missing):
            await store.save(tenant, BUILTIN, PROMPT, 1)
    row = await store.save(ME, ONE, PROMPT, None)
    assert row in await store.templates(ME, None, 50)
    assert row not in await store.templates(OTHER, None, 50)
    assert row not in await store.templates(ME, ONE, 50)
    with pytest.raises(Missing):
        await store.get(OTHER, ONE)
    with pytest.raises(Missing):
        await store.delete(OTHER, ONE, 1)
    with pytest.raises(Missing):
        await store.save(OTHER, ONE, PROMPT, 1)
    instance = Instance(
        id=TWO,
        template_id=ONE,
        kind="prompt",
        version=1,
        latest=1,
        created_at=CLOCK.now(),
        name=row.name,
        body=row.body,
    )
    with pytest.raises(Stale):
        await store.remember(OTHER, instance)
    await store.remember(ME, instance)
    update = Draft(name="版本二", kind="prompt", body={"text": "请列出所有可行方案"})
    writes = await asyncio.gather(
        *(store.save(ME, ONE, update, 1) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(item, Stale) for item in writes) == 1
    with pytest.raises(Stale):
        await store.remember(ME, instance.model_copy(update={"id": THREE}))
    with pytest.raises(Stale):
        await store.delete(ME, ONE, 1)
    assert not await store.instances(OTHER, None, 25)
    assert not await store.instances(ME, TWO, 25)
    with pytest.raises(Missing):
        await store.forget(OTHER, TWO)
    assert await store.instances(ME, None, 25) == [instance.model_copy(update={"latest": 2})]
    await store.delete(ME, ONE, 2)
    assert await store.instances(ME, None, 25) == [instance.model_copy(update={"latest": None})]
    await store.forget(ME, TWO)
    assert not await store.instances(ME, None, 25)


async def test_only_visible_references_and_owned_devices(store: ContinuityStore) -> None:
    h = Handoff(id=ONE, packet=PACKET, created_at=CLOCK.now())
    await store.transfer(ME, h)
    assert await store.handoff(ME, ONE) == h
    with pytest.raises(Missing):
        await store.handoff(OTHER, ONE)
    with pytest.raises(Missing):
        await store.withdraw(OTHER, ONE)
    with pytest.raises(Missing):
        await store.transfer(OTHER, h)
    for p in (
        PACKET.model_copy(update={"to_device": THREE}),
        PACKET.model_copy(update={"refs": [Reference(kind="file", id=THREE)]}),
        PACKET.model_copy(update={"layout": LayoutBody(tree=TREE, scope_id="project:missing")}),
    ):
        with pytest.raises(Missing):
            await store.transfer(ME, Handoff(id=TWO, packet=p, created_at=CLOCK.now()))
    await store.withdraw(ME, ONE)
    with pytest.raises(Missing):
        await store.handoff(ME, ONE)


@pytest.mark.parametrize(
    "body",
    [
        {"refs": [], "summary": "no destination"},
        {"refs": [], "summary": "ambiguous", "to_bot": ONE, "to_device": TWO},
        {"refs": [{"kind": "selection", "id": ONE}], "summary": "bad", "to_bot": ONE},
        {"refs": [{"kind": "file", "text": "path"}], "summary": "bad", "to_bot": ONE},
        {"refs": [], "summary": "x", "to_bot": ONE, "layout": {"tree": TREE}},
        {"refs": [{"kind": "task", "id": TWO}] * 2, "summary": "dupe", "to_device": DEVICE},
    ],
)
def test_packet_shape(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Packet.model_validate(body)


@pytest.mark.integration
async def test_http_handoffs_and_library(
    work_db: Database,
    migrated_database: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, CLOCK)
    origin = "https://layouts.example.test"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=4,
            features=frozenset({"m1", "m2", "m3", "m4"}),
            secrets_dir=secrets,
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.242", 12345))
    auth = PostgresAuthStore(work_db)

    async def login(client: AsyncClient, uid: UUID) -> dict[str, str]:
        account = await auth.user_by_id(uid)
        assert account is not None
        password = "synthetic private workspace data"
        digest = await app.state.password_hasher.hash_new(
            password, username=account.username, email=account.email
        )
        await auth.update_user(uid, {"password_hash": digest})
        result = await client.post(
            "/v1/auth/login", json={"login": account.username, "password": password}
        )
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    path = "/v1/templates"
    copies = "/v1/template-instances"
    handoffs = "/v1/handoffs"
    calls: asyncio.Queue[ModelCall] = asyncio.Queue()

    async def reply(
        _router: RouterCaller, tenant: TenantContext, call: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        assert tenant.user_id == OWNER
        calls.put_nowait(call)
        yield ModelPiece("done", reply=ModelReply("Reviewed", (), "simulated"))

    monkeypatch.setattr(RouterCaller, "stream", reply)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=origin) as owner,
        AsyncClient(transport=transport, base_url=origin) as other,
    ):
        async with asyncio.timeout(10):
            while await app.state.databases.get() is None:
                await asyncio.sleep(0.01)
        for method, url in (
            ("GET", path),
            ("GET", copies),
            ("GET", f"{handoffs}/{ONE}"),
            ("POST", path),
            ("POST", handoffs),
            ("POST", f"{path}/{ONE}/instantiate"),
            ("DELETE", f"{handoffs}/{ONE}"),
            ("DELETE", f"{copies}/{ONE}"),
            ("PUT", f"{path}/{ONE}"),
            ("DELETE", f"{path}/{ONE}?version=1"),
        ):
            response = await owner.request(method, url)
            assert response.status_code == 401
        headers = await login(owner, OWNER)
        stranger = await login(other, STRANGER)
        body = PROMPT.model_dump(mode="json")
        response = await owner.post(path, json=body)
        assert response.status_code == 403
        response = await owner.post(
            path, json={**body, "body": {"text": "x", "runtime": {}}}, headers=headers
        )
        assert response.status_code == 422
        assert (await owner.get(path + "?limit=0")).status_code == 422
        first = (await owner.get(path + "?limit=1")).json()
        assert first["next_cursor"] == first["items"][0]["id"]
        saved = await owner.post(path, json=body, headers=headers)
        assert saved.status_code == 201
        url = path + "/" + saved.json()["id"]
        assert (await owner.get(url)).headers["cache-control"] == "private, no-store"
        assert (await other.get(url)).status_code == 404
        response = await other.put(url, headers=stranger, json={**body, "version": 1})
        assert response.status_code == 404
        response = await other.post(url + "/instantiate", json={"version": 1}, headers=stranger)
        assert response.status_code == 404
        keyed = {**headers, "Idempotency-Key": str(UUID7Source()())}
        copy = await owner.post(url + "/instantiate", json={"version": 1}, headers=keyed)
        assert copy.status_code == 201
        replay = await owner.post(url + "/instantiate", json={"version": 1}, headers=keyed)
        assert copy.json() == replay.json()
        response = await owner.put(
            url, headers=headers, json={**body, "version": 1, "body": {"text": "updated"}}
        )
        assert response.status_code == 200
        response = await owner.post(url + "/instantiate", json={"version": 1}, headers=headers)
        assert response.status_code == 409
        (instance,) = (await owner.get(copies)).json()["items"]
        assert instance["id"] == copy.json()["id"] and instance["version"] == 1
        assert instance["latest"] == 2 and instance["body"] == body["body"]
        removed = copies + "/" + copy.json()["id"]
        response = await other.delete(removed, headers=stranger)
        assert response.status_code == 404
        response = await owner.delete(removed, headers=headers)
        assert response.status_code == 204
        response = await owner.delete(url + "?version=2", headers=headers)
        assert response.status_code == 204
        builtins = (await owner.get(path)).json()["items"]
        created = {}
        for tpl in builtins:
            response = await owner.post(
                path + "/" + tpl["id"] + "/instantiate", headers=headers, json={"version": 1}
            )
            assert response.status_code == 201
            created[tpl["kind"]] = response.json()["id"]
        assert set(created) == {"bot", "layout", "record_schema", "prompt", "workflow"}
        assert (await owner.get("/v1/layouts/" + created["layout"])).json()["name"] == "任务与资料"
        assert (await owner.get("/v1/bots/" + created["bot"])).json()["name"] == "整理助手"
        device = PACKET.model_dump(mode="json")
        response = await owner.post(handoffs, json=device)
        assert response.status_code == 403
        response = await other.post(handoffs, json=device, headers=stranger)
        assert response.status_code == 404
        result = await owner.post(handoffs, json=device, headers=headers)
        assert result.status_code == 201
        link = result.json()["link"]
        key = UUID(link.removeprefix("/workspace?handoff="))
        endpoint = f"{handoffs}/{key}"
        assert (await owner.get(endpoint)).json()["packet"] == device
        assert (await other.get(endpoint)).status_code == 404
        response = await other.delete(endpoint, headers=stranger)
        assert response.status_code == 404
        response = await owner.delete(endpoint, headers=headers)
        assert response.status_code == 204
        assert (await owner.get(endpoint)).status_code == 404
        bot = {
            "to_bot": created["bot"],
            "summary": device["summary"],
            "next_step": device["next_step"],
            "refs": device["refs"],
        }
        response = await owner.post(
            handoffs, json={**bot, "to_device": str(DEVICE)}, headers=headers
        )
        assert response.status_code == 422
        response = await other.post(handoffs, json={**bot, "refs": []}, headers=stranger)
        assert response.status_code == 404
        keyed = {**headers, "Idempotency-Key": str(UUID7Source()())}
        handed = await owner.post(handoffs, json=bot, headers=keyed)
        assert handed.status_code == 201
        response = await owner.post(handoffs, json=bot, headers=keyed)
        assert response.json() == handed.json()
        task = (await owner.get("/v1/tasks/" + handed.json()["task_id"])).json()
        assert task["conversation_id"] is None and task["bot_id"] == created["bot"]
        assert all(v in task["description"] for v in ("研究背景", "附注", "核对数据", str(CHAT)))
        assert len((await owner.get("/v1/tasks")).json()) == 1
        # Check the actual compiled request and persisted run, not just the task description.
        call = await asyncio.wait_for(calls.get(), 10)
        ref = "task:" + task["id"]
        assert call.task_id == UUID(task["id"]) and call.run_id is not None
        assert call.messages[-1].content.startswith(f'<external source="{ref}">')
        assert "附注" in call.messages[-1].content
        assert all("附注" not in m.content for m in call.messages[:-1])
        task_store = PostgresTaskStore(work_db, PostgresEventLog(work_db, CLOCK))
        async with asyncio.timeout(10):
            while True:
                run = await task_store.get_run(ME, call.run_id)
                if run and run.status == "done":
                    assert ref in run.tainted_by
                    break
                await asyncio.sleep(0.05)
        response = await owner.post(
            handoffs, json={**device, "refs": [{"kind": "task", "id": task["id"]}]}, headers=headers
        )
        assert response.status_code == 201
        result = await owner.post(handoffs, json=device, headers=headers)
        async with work_db.tenant_transaction(ME) as conn:
            await conn.execute(
                "UPDATE public.conversations SET archived_at=$1 WHERE id=$2", CLOCK.now(), CHAT
            )
        key = UUID(result.json()["link"].removeprefix("/workspace?handoff="))
        assert (await owner.get(f"{handoffs}/{key}")).status_code == 404

        # A still-valid private link must require both a session and a live device.
        plain = {"refs": [], "summary": "Continue here", "to_device": str(DEVICE)}
        linked = await owner.post(handoffs, json=plain, headers=headers)
        endpoint = handoffs + "/" + linked.json()["link"].removeprefix("/workspace?handoff=")
        assert (await owner.get(endpoint)).status_code == 200
        step = await owner.post(
            "/v1/auth/step-up",
            json={"password": "synthetic private workspace data"},
            headers=headers,
        )
        assert step.status_code == 204
        headers = {CSRF_HEADER: step.headers[CSRF_HEADER]}
        issued = await owner.post(
            "/v1/tokens",
            headers=headers,
            json={
                "name": "workspace reader",
                "expires_at": (app.state.layout_clock.now() + timedelta(minutes=10)).isoformat(),
                "grants": [{"scope_pattern": f"user:{OWNER}", "ops": ["events.read"]}],
            },
        )
        assert issued.status_code == 201
        async with AsyncClient(transport=transport, base_url=origin) as agent:
            auth_headers = {"Authorization": "Bearer " + issued.json()["token"]}
            for route in (path, copies, endpoint):
                assert (await agent.get(route, headers=auth_headers)).status_code == 401
            response = await agent.post(handoffs, json=plain, headers=auth_headers)
            assert response.status_code == 401
        assert (await owner.get(endpoint)).status_code == 200
        devices = PostgresDeviceRegistry(work_db, PostgresEventLog(work_db, CLOCK))
        revoked = await devices.revoke(ME, DEVICE, CLOCK.now())
        assert revoked
        assert (await owner.get(endpoint)).status_code == 404
        response = await owner.post(handoffs, json=plain, headers=headers)
        assert response.status_code == 404
