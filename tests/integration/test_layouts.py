"""Shared layout contract plus cookie, tenant and idempotency checks over HTTP."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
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
from mantle.core.ids import UUID7Source
from mantle.core.protocol import JsonObject
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.layouts import PostgresLayoutStore
from mantle.substrate.layouts_fakes import InMemoryLayoutStore
from mantle.substrate.layouts_protocol import (
    InvalidLayout,
    LayoutConflict,
    LayoutDraft,
    LayoutExists,
    LayoutStore,
    LayoutUnavailable,
    validate_layout,
)
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import RecordDraft
from mantle.substrate.scopes import PostgresScopeStore

ME = TenantContext(OWNER)
OTHER = TenantContext(STRANGER)
ROOT = f"user:{OWNER}"
PROJECT = f"{ROOT}/project:vision"
ONE, TWO, THREE, CHAT = (UUID(int=i) for i in range(9101, 9105))
NOTE, ITEM, DEVICE = (UUID(int=i) for i in range(9105, 9108))
CLOCK = FakeClock(SystemClock().now())
TREE: JsonObject = {"type": "group", "tabs": ["tasks", "devices"], "active": "tasks"}
HOME = LayoutDraft(None, "Focus", TREE, True)
CHAT_TREE: JsonObject = {"type": "group", "tabs": [f"chat:{CHAT}"], "active": f"chat:{CHAT}"}
PROJECT_DRAFT = replace(
    HOME,
    scope_id=PROJECT,
    tree={"type": "split", "dir": "row", "sizes": [55, 45], "children": [TREE, CHAT_TREE]},
)


@pytest.fixture
async def layout_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        events = PostgresEventLog(group_db, CLOCK)
        await PostgresScopeStore(group_db, events).create(
            ME, ROOT, "project", "vision", None, CLOCK.now()
        )
        await PostgresConversationStore(group_db, events).create(
            ME, ConversationDraft(CHAT, "project", PROJECT), CLOCK.now()
        )
        records = PostgresRecordStore(group_db, events)
        await records.create(
            ME, RecordDraft(NOTE, PROJECT, "note", {"text": "Private note"}), CLOCK.now()
        )
        await records.create(ME, RecordDraft(ITEM, PROJECT, "item", {"title": "Run"}), CLOCK.now())
        async with group_db.tenant_transaction(ME) as conn:
            await conn.execute(
                """
                INSERT INTO public.devices (
                    id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
                    excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                    last_inventory_at,protocol_version,client_version
                ) VALUES ($1,'user',$2,'Laptop','{}','{}','{}',$3,'{}',$4,$5,$6,$7,$7,4,'0.1.0')
                """,
                DEVICE,
                OWNER,
                b"h" * 32,
                b"k" * 32,
                "d402",
                CLOCK.now() + timedelta(days=30),
                CLOCK.now(),
            )
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.devices WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.layouts WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.idempotency_keys WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def layouts(request: pytest.FixtureRequest) -> LayoutStore:
    if request.param == "postgres":
        return PostgresLayoutStore(request.getfixturevalue("layout_db"))
    store = InMemoryLayoutStore()
    store.scopes.add((OWNER, PROJECT))
    store.records[OWNER, PROJECT, NOTE] = "note"
    store.records[OWNER, PROJECT, ITEM] = "item"
    store.devices.add((OWNER, DEVICE))
    store.chats.update(((OWNER, PROJECT, CHAT), (OWNER, None, CHAT)))
    return store


async def test_private_snapshots_and_references(layouts: LayoutStore) -> None:
    now = CLOCK.now()
    saved = await layouts.save(ME, ONE, PROJECT_DRAFT, now)
    assert saved.version == 1 and saved.tree == PROJECT_DRAFT.tree
    assert await layouts.get(ME, ONE) == saved
    assert await layouts.list_layouts(ME, PROJECT) == [saved]
    assert await layouts.list_layouts(OTHER, None) == []
    with pytest.raises(LayoutUnavailable):
        await layouts.list_layouts(OTHER, PROJECT)
    with pytest.raises(LayoutUnavailable):
        await layouts.get(OTHER, ONE)
    with pytest.raises(LayoutUnavailable):
        await layouts.save(OTHER, TWO, PROJECT_DRAFT, now)
    with pytest.raises(LayoutUnavailable):
        await layouts.save(OTHER, TWO, replace(HOME, tree=CHAT_TREE), now)
    with pytest.raises(LayoutUnavailable):
        await layouts.save(OTHER, ONE, HOME, now, expected=1)
    with pytest.raises(LayoutUnavailable):
        await layouts.delete(OTHER, ONE, 1)
    with pytest.raises(LayoutConflict):
        await layouts.save(ME, ONE, HOME, now, expected=1)
    with pytest.raises(InvalidLayout):
        await layouts.save(ME, TWO, replace(HOME, tree={}), now)
    assert await layouts.get(ME, ONE) == saved


def panel_draft(*keys: str, scope: str | None = PROJECT) -> LayoutDraft:
    return replace(
        HOME, scope_id=scope, tree={"type": "group", "active": "tasks", "tabs": ["tasks", *keys]}
    )


async def test_panel_targets_require_own_context_including_inactive_tabs(
    layouts: LayoutStore,
) -> None:
    now = CLOCK.now()
    draft = panel_draft(
        "files",
        "documents",
        "records",
        f"documents:{NOTE}",
        f"records:{NOTE}",
        f"records:{ITEM}",
        f"files:{DEVICE}",
    )
    saved = await layouts.save(ME, ONE, draft, now)
    assert (await layouts.get(ME, ONE)).tree == draft.tree
    for denied in (f"documents:{ITEM}", f"records:{CHAT}", f"files:{CHAT}"):
        with pytest.raises(LayoutUnavailable):
            await layouts.save(ME, ONE, panel_draft(denied), now, expected=1)
    for wrong_scope in (f"documents:{NOTE}", f"records:{ITEM}"):
        with pytest.raises(LayoutUnavailable):
            await layouts.save(ME, TWO, panel_draft(wrong_scope, scope=None), now)
    for foreign in (f"documents:{NOTE}", f"records:{ITEM}", f"files:{DEVICE}"):
        with pytest.raises(LayoutUnavailable):
            await layouts.save(OTHER, TWO, panel_draft(foreign, scope=None), now)
    assert await layouts.get(ME, ONE) == saved


@pytest.mark.parametrize(
    "panel",
    [
        "files:/etc",
        "files:",
        "records:123",
        "documents:../",
        "records:https://example.test",
        f"tasks:{NOTE}",
        f"records:{NOTE}:extra",
        "plugin:demo",
        f"files:{DEVICE.hex}",
    ],
)
def test_rejects_unknown_panel_parameters(panel: str) -> None:
    with pytest.raises(InvalidLayout):
        validate_layout(panel_draft(panel))


async def test_versioned_default_and_cursor(layouts: LayoutStore) -> None:
    now = CLOCK.now()
    await layouts.save(ME, ONE, HOME, now)
    second = await layouts.save(ME, TWO, replace(HOME, name="Writing"), now)
    project = await layouts.save(ME, THREE, PROJECT_DRAFT, now)
    with pytest.raises(LayoutExists):
        await layouts.save(ME, ONE, replace(HOME, name="WRITING"), now, expected=2)
    first = await layouts.get(ME, ONE)
    assert first.version == 2 and not first.is_default
    assert await layouts.list_layouts(ME, None, limit=1) == [first]
    assert await layouts.list_layouts(ME, None, after=ONE) == [second]
    assert await layouts.list_layouts(ME, PROJECT) == [project]
    with pytest.raises(LayoutConflict):
        await layouts.save(ME, ONE, HOME, now, expected=1)
    with pytest.raises(LayoutConflict):
        await layouts.delete(ME, ONE, 1)
    await layouts.delete(ME, ONE, 2)
    with pytest.raises(LayoutUnavailable):
        await layouts.get(ME, ONE)


async def test_concurrent_writers(layouts: LayoutStore) -> None:
    now = CLOCK.now()
    await asyncio.gather(
        layouts.save(ME, ONE, HOME, now),
        layouts.save(ME, TWO, replace(HOME, name="Reviews"), now),
    )
    rows = await layouts.list_layouts(ME, None)
    assert sum(row.is_default for row in rows) == 1
    assert sorted(row.version for row in rows) == [1, 2]
    winner = next(row for row in rows if row.is_default)
    results = await asyncio.gather(
        *(
            layouts.save(ME, winner.id, replace(HOME, name=name), now, expected=1)
            for name in ("Left", "Right")
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(row, LayoutConflict) for row in results) == 1
    assert (await layouts.get(ME, winner.id)).version == 2


@pytest.mark.parametrize(
    "tree",
    [
        {},
        {**TREE, "active": "memory"},
        {**TREE, "tabs": ["tasks", "tasks"]},
        {**TREE, "url": "https://example.test"},
        {**TREE, "tabs": ["tasks", "chat:invalid"]},
        {**TREE, "tabs": ["tasks", "javascript:bad"]},
        {**PROJECT_DRAFT.tree, "sizes": [1, 99]},
        {**PROJECT_DRAFT.tree, "sizes": [40, 40]},
        {**PROJECT_DRAFT.tree, "dir": "left"},
        {**PROJECT_DRAFT.tree, "children": [TREE, TREE]},
        {**PROJECT_DRAFT.tree, "children": [TREE]},
        {**TREE, "tabs": ["tasks", *[f"chat:{UUID(int=i)}" for i in range(24)]]},
    ],
)
def test_layout_shape(tree: JsonObject) -> None:
    with pytest.raises(InvalidLayout):
        validate_layout(replace(HOME, tree=tree))


@pytest.mark.integration
async def test_gateway_layouts(
    layout_db: Database, migrated_database: DatabaseUrls, tmp_path: Path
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
    auth = PostgresAuthStore(layout_db)

    async def login(client: AsyncClient, uid: UUID) -> dict[str, str]:
        account = await auth.user_by_id(uid)
        assert account is not None
        password = "synthetic saved layout test"
        digest = await app.state.password_hasher.hash_new(
            password, username=account.username, email=account.email
        )
        await auth.update_user(uid, {"password_hash": digest})
        result = await client.post(
            "/v1/auth/login", json={"login": account.username, "password": password}
        )
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    path = "/v1/layouts"
    body = {"name": "Reading", "tree": TREE, "is_default": True}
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
            ("POST", path),
            ("PUT", f"{path}/{ONE}"),
            ("GET", f"{path}/{ONE}"),
            ("DELETE", f"{path}/{ONE}?version=1"),
        ):
            anonymous = await owner.request(method, url)
            assert anonymous.status_code == 401
        bearer = await owner.get(path, headers={"Authorization": "Bearer synthetic"})
        assert bearer.status_code == 401
        headers = await login(owner, OWNER)
        stranger = await login(other, STRANGER)
        no_csrf = await owner.post(path, json=body)
        assert no_csrf.status_code == 403
        invalid_tree = await owner.post(path, json={**body, "tree": {}}, headers=headers)
        assert invalid_tree.status_code == 422
        invalid_name = await owner.post(path, json={**body, "name": "  "}, headers=headers)
        assert invalid_name.status_code == 422
        keyed = {**headers, "Idempotency-Key": str(UUID7Source()())}
        created = await owner.post(path, json=body, headers=keyed)
        assert created.status_code == 201
        first = created.json()
        replay = await owner.post(path, json=body, headers=keyed)
        assert replay.headers["Idempotent-Replayed"] == "true" and replay.json() == first
        mismatch = await owner.post(path, json={**body, "name": "Edit"}, headers=keyed)
        assert mismatch.status_code == 422
        duplicate = await owner.post(path, json=body, headers=headers)
        assert duplicate.status_code == 409
        foreign_create = await other.post(
            path, json={**body, "scope_id": PROJECT}, headers=stranger
        )
        assert foreign_create.status_code == 404
        assert (await other.get(path, params={"scope_id": PROJECT})).status_code == 404
        assert (await other.get(path)).json()["items"] == []
        url = f"{path}/{first['id']}"
        update = {**body, "name": "Write", "version": 1}
        assert (await other.get(url)).status_code == 404
        foreign_write = await other.put(url, headers=stranger, json=update)
        assert foreign_write.status_code == 404
        foreign_delete = await other.delete(url + "?version=1", headers=stranger)
        assert foreign_delete.status_code == 404
        no_csrf_write = await owner.put(url, json=update)
        assert no_csrf_write.status_code == 403
        no_csrf_delete = await owner.delete(url + "?version=1")
        assert no_csrf_delete.status_code == 403
        assert (await owner.get(url)).json() == first
        assert (await owner.get(path)).json()["items"] == [first]
        assert (await owner.get(path + "?limit=201")).status_code == 422
        project_body = {**body, "scope_id": PROJECT, "tree": PROJECT_DRAFT.tree}
        for name in ("Experiment", "Meeting"):
            response = await owner.post(path, json={**project_body, "name": name}, headers=headers)
            assert response.status_code == 201
        params = {"scope_id": PROJECT, "limit": "1"}
        page = (await owner.get(path, params=params)).json()
        assert page["items"][0]["name"] == "Experiment" and not page["items"][0]["is_default"]
        assert page["next_cursor"] == page["items"][0]["id"]
        params["cursor"] = page["next_cursor"]
        more = (await owner.get(path, params=params)).json()
        assert more["items"][0]["name"] == "Meeting" and more["items"][0]["is_default"]
        assert more["next_cursor"] is None
        assert (await owner.get(url)).json() == first
        async with layout_db.tenant_transaction(OTHER) as conn:
            assert not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM public.layouts)")
        updated = await owner.put(url, json=update, headers=headers)
        assert updated.status_code == 200 and updated.json()["version"] == 2
        stale_write = await owner.put(url, json=update, headers=headers)
        assert stale_write.status_code == 409
        stale_delete = await owner.delete(url + "?version=1", headers=headers)
        assert stale_delete.status_code == 409
        removed = await owner.delete(url + "?version=2", headers=headers)
        assert removed.status_code == 204
        assert (await owner.get(url)).status_code == 404
