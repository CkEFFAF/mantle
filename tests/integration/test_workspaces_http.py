"""Workspace provisioning over HTTP (0007 §3)."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.auth.principal import background_principal
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.fabric.connector_discovery import DiscoveryRequest, DiscoveryResponse
from mantle.gateway.app import create_app
from mantle.gateway.platform import owner_platform
from mantle.runtime.platform_tools import NewBot, PlatformError
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.triggers_protocol import Trigger

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_workspace_bootstrap_http(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.122", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
            asyncio.timeout(30),
        ):
            while (db := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            auth = PostgresAuthStore(db)

            async def login(
                client: AsyncClient, user_id: UUID, *, step_up: bool = True
            ) -> dict[str, str]:
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": digest})
                reply = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
                )
                assert reply.status_code == 200
                if not step_up:
                    return {CSRF_HEADER: reply.json()["csrf_token"]}
                stepped = await client.post(
                    "/v1/auth/step-up",
                    json={"password": PASSWORD},
                    headers={CSRF_HEADER: reply.json()["csrf_token"]},
                )
                assert stepped.status_code == 204
                return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

            assert (await owner.get("/v1/workspaces")).status_code == 401
            assert (await owner.post("/v1/workspaces/bootstrap")).status_code == 401
            assert (await owner.get("/v1/settings/effective")).status_code == 401
            assert (await owner.get("/v1/automation/overview")).status_code == 401
            headers = await login(owner, OWNER, step_up=False)
            other_headers = await login(stranger, STRANGER, step_up=False)
            assert (
                await owner.post("/v1/workspaces/bootstrap")
            ).status_code == 403  # no CSRF header

            empty = await stranger.get("/v1/automation/overview?workspace=research")
            assert empty.status_code == 200 and empty.json()["key"] == "research"
            assert empty.json()["bots"] == [] and empty.json()["items"] == []
            before = (await owner.get("/v1/workspaces")).json()
            assert [w["key"] for w in before] == ["research", "learning", "daily"]
            assert all(w["group_id"] is None and not w["bot_ids"] for w in before)

            made = await owner.post("/v1/workspaces/bootstrap", headers=headers)
            assert made.status_code == 200, made.text
            spaces = made.json()
            assert all(w["group_id"] and w["bot_ids"] and "group" in w["created"] for w in spaces)
            bots = (await owner.get("/v1/bots")).json()
            assert len(bots) == sum(len(w["bot_ids"]) for w in spaces) == 13
            assert {b["projects"][0] for b in bots} == {w["hub_id"] for w in spaces}

            # Re-read the persisted policy through the owner-only bot endpoint.
            for slug, role, expected in (
                ("research-partner", "research@1", "allow"),
                ("lab-runner", "lab@1", "allow"),
                ("code-helper", "coding@1", "ask"),
            ):
                member = next(b for b in bots if b["slug"] == slug)
                assert member["role"] == role
                rules = {r["action"]: r["decision"] for r in member["permission_mode"]["rules"]}
                assert len(rules) == 9
                assert rules["research.finding.write"] == expected
                assert rules["research.test_eval.request"] == (
                    "ask" if slug == "lab-runner" else "deny"
                )
                assert rules["research.stop_rule.write"] == "deny"

            again = (await owner.post("/v1/workspaces/bootstrap", headers=headers)).json()
            assert all(not w["created"] for w in again)
            assert [w["group_id"] for w in again] == [w["group_id"] for w in spaces]
            assert len((await owner.get("/v1/bots")).json()) == 13

            # Another account sees only its own (empty) workspaces and none of the owner's chats.
            theirs = (await stranger.get("/v1/workspaces")).json()
            assert all(not w["bot_ids"] and w["group_id"] is None for w in theirs)
            for space in spaces:
                reply = await stranger.get(f"/v1/conversations/{space['group_id']}")
                assert reply.status_code == 404
            remote = _Catalog()
            app.state.connector_transport = remote
            await _check_connectors(owner, stranger, headers, other_headers, spaces, remote)
            await _check_workspace_configuration(
                owner, stranger, headers, other_headers, spaces, origin, transport
            )
            await _check_overview(owner, stranger, spaces, db, headers)
            await _check_platform(owner, db)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            conn.execute("DELETE FROM public.connectors WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute("DELETE FROM public.triggers WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute(
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])", owners
            )
            conn.execute("DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project', 'domain')",
                owners,
            )


async def _check_platform(owner: AsyncClient, db: Database) -> None:
    """What a bot does through its tools shows up on the owner's own pages, and pins stick."""
    clock, events = SystemClock(), PostgresEventLog(db, SystemClock())
    bots, templates = PostgresBotStore(db, events), PostgresTemplateStore(db)
    platform = owner_platform(db, events, clock, UUID7Source(), bots, templates)
    ctx = background_principal(OWNER).tenant()
    new = NewBot("审稿人", "research", "投稿前审阅", "直说", "learning")
    made = await platform.create_bot(ctx, new)
    assert made.workspaces == ("learning",)

    async def learning() -> dict[str, Any]:
        rows = (await owner.get("/v1/workspaces")).json()
        return next(w for w in rows if w["key"] == "learning")

    space = await learning()
    group = UUID(space["group_id"])
    assert str(made.id) in space["bot_ids"]
    chat = (await owner.get(f"/v1/conversations/{group}")).json()
    assert str(made.id) in chat["bot_ids"]
    # The workspace's own group follows its roster in both directions.
    renamed = await platform.update_chat(ctx, group, "自习室", (), (made.id,))
    assert renamed.title == "自习室" and "审稿人" not in renamed.bots
    assert str(made.id) not in (await learning())["bot_ids"]
    small = await platform.create_chat(ctx, "投稿", (made.id,), "learning")
    assert small.bots == ("审稿人",) and small.workspace == "learning"
    with pytest.raises(PlatformError):
        await platform.update_chat(ctx, UUID(int=1), "x", (), ())

    space = await learning()
    pins = [f"chat:{small.id}", f"bot:{made.id}"]
    session = await owner.get("/v1/auth/session")  # Earlier step-ups replaced the token.
    headers = {CSRF_HEADER: session.json()["csrf_token"]}
    body = {"if_version": space["version"], "settings": {"ui.pins": pins}}
    saved = await owner.patch(f"/v1/workspaces/{space['id']}", json=body, headers=headers)
    assert saved.status_code == 200 and saved.json()["settings"]["ui.pins"] == pins
    # As large as the panels may get in Chinese, which is far beyond any other setting.
    panels = [
        {"id": f"p{n:03}", "kind": "note", "title": "笔记", "body": "记" * 8000} for n in range(12)
    ]
    body = {"if_version": saved.json()["version"], "settings": {"ui.panels": panels}}
    saved = await owner.patch(f"/v1/workspaces/{space['id']}", json=body, headers=headers)
    assert saved.status_code == 200 and saved.json()["settings"]["ui.panels"] == panels
    assert saved.json()["settings"]["ui.pins"] == pins
    settings = await owner.get("/v1/settings/effective", params={"workspace": space["id"]})
    assert settings.status_code == 200 and not any(
        key.startswith("ui.") for key in settings.json()["settings"]
    )


class _Catalog:
    """Only the external MCP transport is fake. All HTTP and database checks stay active."""

    def __init__(self) -> None:
        self.changed = False
        self.calls = 0

    @asynccontextmanager
    async def request(self, req: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
        self.calls += 1
        assert req.headers.get("Authorization") == "Bearer synthetic-connector-fixture"
        msg = json.loads(req.body)
        if msg["method"] == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture", "version": "1"},
            }
        elif msg["method"] == "tools/list":
            schema = {"type": "object", "properties": {"page": {"type": "integer"}}}
            if self.changed:
                schema["required"] = ["page"]
            result = {"tools": [{"name": "list_files", "inputSchema": schema}]}
        else:
            assert msg["method"] == "notifications/initialized"
            result = {}

        async def body() -> AsyncIterator[bytes]:
            if "id" in msg:
                yield json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode()

        yield DiscoveryResponse(
            200 if "id" in msg else 202, (("content-type", "application/json"),), body()
        )


async def _check_connectors(
    owner: AsyncClient,
    stranger: AsyncClient,
    headers: dict[str, str],
    other_headers: dict[str, str],
    spaces: list[dict[str, object]],
    remote: _Catalog,
) -> None:
    path = "/v1/connectors"
    learning = next(w["id"] for w in spaces if w["key"] == "learning")
    payload = {
        "name": "Fixture",
        "url": "https://api.example.org/mcp",
        "auth_kind": "bearer",
        "secret": "synthetic-connector-fixture",
        "workspaces": [learning],
    }
    assert (await owner.post(path, json=payload)).status_code == 403
    assert (await stranger.post(path, json=payload, headers=other_headers)).status_code == 404
    assert remote.calls == 0
    result = await owner.post(path, json=payload, headers=headers)
    assert result.status_code == 201, result.text
    assert "synthetic-connector-fixture" not in result.text and "secret" not in result.json()
    row = result.json()
    resource = f"{path}/{row['id']}"
    assert not row["tool_policy"]["list_files"]["enabled"]
    assert (await stranger.get(resource)).status_code == 404
    assert (await stranger.get(path)).json()["items"] == []

    async def assigned(key: str) -> dict[str, object]:
        answer = await owner.get("/v1/settings/effective", params={"workspace": key})
        assert answer.status_code == 200
        return answer.json()["settings"]["connectors.enabled"]

    assert await assigned("learning") == {
        "value": [row["id"]],
        "source": "workspace",
        "available": True,
    }
    assert (await assigned("daily"))["value"] == []
    review = {
        "name": "list_files",
        "input_schema_hash": row["tools"][0]["input_schema_hash"],
        "policy": {"enabled": True, "action_class": "read", "decision": "ask"},
    }
    change = {"version": row["version"], "tool_reviews": [review]}
    assert (await owner.patch(resource, headers=headers, json=change)).status_code == 422
    saved = await owner.patch(
        resource, headers=headers, json={**change, "acknowledge_changes": True}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["tool_policy"]["list_files"]["enabled"]
    remote.changed = True
    updated = await owner.post(
        resource + "/refresh", headers=headers, json={"version": saved.json()["version"]}
    )
    assert updated.status_code == 200, updated.text
    assert not updated.json()["tool_policy"]["list_files"]["enabled"]
    changes = (await owner.get(resource + "/changes")).json()
    assert changes[0]["changed"] == ["list_files"]
    assert (
        await owner.delete(resource, headers=headers, params={"version": updated.json()["version"]})
    ).status_code == 204
    assert (await assigned("learning"))["value"] == []


async def _check_overview(owner, stranger, spaces, db, headers):
    _, learning, daily = spaces
    bot = daily["bot_ids"][0]
    path = "/v1/automation/overview"
    route = path + "?workspace=" + daily["id"]
    ctx = TenantContext(OWNER)
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    store = PostgresTriggerStore(db, PostgresEventLog(db, clock))
    async with store.unit(ctx) as work:
        await store.create(
            ctx,
            Trigger(
                UUID(int=95421),
                UUID(bot),
                "Daily report",
                "schedule",
                {"cron": "0 9 * * *"},
                {"conversation_id": daily["group_id"], "description": "PRIVATE_INSTRUCTIONS"},
                True,
                now + timedelta(days=1),
                now,
                now,
                now,
            ),
            work,
        )
    reply = await owner.get(route)
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    assert "PRIVATE_INSTRUCTIONS" not in reply.text and "task_template" not in reply.text
    payload = reply.json()
    assert payload == (await owner.get(path + "?workspace=daily")).json()
    assert payload["workspace"] == daily["id"] and payload["key"] == "daily"
    assert [r["bot_id"] for r in payload["bots"]] == daily["bot_ids"]
    assert payload["summary"]["schedule"] == payload["bots"][0]["schedule"] == 1
    assert payload["items"][0]["source"] == "routine"
    assert payload["summary"]["next_fire_at"] == payload["items"][0]["next_fire_at"]
    assert payload["summary"]["next_fire_at"]
    assert (await owner.get(path)).json()["items"] == payload["items"]
    assert (await owner.get(path + "?workspace=" + learning["id"])).json()["items"] == []
    assert (await stranger.get(path + "?workspace=daily")).json()["items"] == []
    denied = await stranger.get(route)
    assert denied.status_code == 404 and denied.json()["error"]["code"] == "not_found"
    assert (await owner.get(path + "?workspace=c-no-such-workspace")).status_code == 404
    for invalid in ("", "a" * 37, "BAD_PRIVATE_SELECTOR"):
        bad = await owner.get(path, params={"workspace": invalid})
        assert bad.status_code == 422 and "BAD_PRIVATE_SELECTOR" not in bad.text
    step = await owner.post("/v1/auth/step-up", json={"password": PASSWORD}, headers=headers)
    assert step.status_code == 204
    token = await owner.post(
        "/v1/tokens",
        json={
            "name": "Private browser boundary",
            "expires_at": (now + timedelta(minutes=10)).isoformat(),
            "grants": [{"scope_pattern": f"user:{OWNER}", "ops": ["conversations.read"]}],
        },
        headers={CSRF_HEADER: step.headers[CSRF_HEADER]},
    )
    assert token.status_code == 201
    forbidden = await owner.get(route, headers={"Authorization": "Bearer " + token.json()["token"]})
    assert forbidden.status_code == 401


async def _check_workspace_configuration(
    owner, stranger, headers, other_headers, spaces, origin, transport
):
    research, learning, daily = spaces
    resource = "/v1/workspaces"
    path = resource + "/" + research["id"]
    patch = {"if_version": research["version"], "title": "研究组"}
    roster = {"if_version": research["version"], "bots": []}
    new = {"key": "c-team", "title": "协作"}
    for method, url, data in (
        ("POST", resource, new),
        ("PATCH", path, patch),
        ("PUT", path + "/bots", roster),
        ("DELETE", path + "?if_version=1", None),
    ):
        async with AsyncClient(transport=transport, base_url=origin) as guest:
            assert (await guest.request(method, url, json=data)).status_code == 401
        assert (await owner.request(method, url, json=data)).status_code == 403
        if method != "POST":
            denied = await stranger.request(method, url, json=data, headers=other_headers)
            assert denied.status_code == 404
            assert denied.json()["error"]["code"] == "not_found"

    assert (await owner.delete(path + "?if_version=1", headers=headers)).status_code == 422
    for bad in (
        {"title": "  "},
        {"title": "x" * 21},
        {"icon": "invalid"},
        {"idx": True},
        {"hidden": "false"},
        {"key": "c-forbidden"},
        {"settings": {"connectors.enabled": []}},
        {"settings": {"automation.paused": "no"}},
        {"settings": {"private": "DO_NOT_REFLECT_THIS"}},
        {"settings": {"budget.daily_cents": -1}},
    ):
        invalid = await owner.patch(path, json={**patch, **bad}, headers=headers)
        assert invalid.status_code == 422
        assert "DO_NOT_REFLECT_THIS" not in invalid.text
    changed = await owner.patch(
        path,
        json={
            **patch,
            "idx": 7,
            "hidden": True,
            "settings": {"routing.profile": "fast", "memory.write_scope": research["scope_id"]},
        },
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    saved = changed.json()
    assert saved["version"] == research["version"] + 1 and saved["hidden"]
    assert saved["group_id"] == research["group_id"]
    effective = "/v1/settings/effective"
    url = effective + "?workspace=" + saved["id"]
    config = await owner.get(url)
    assert config.status_code == 200 and config.headers["cache-control"] == "no-store"
    assert config.json() == (await owner.get(effective + "?workspace=research")).json()
    assert (
        config.json()["workspace"] == saved["id"] and config.json()["version"] == saved["version"]
    )
    assert config.json()["settings"]["routing.profile"] == {
        "value": "fast",
        "source": "workspace",
        "available": True,
    }
    assert config.json()["settings"]["memory.write_scope"]["value"] == research["scope_id"]
    assert (await stranger.get(url)).status_code == 404
    assert (await owner.get(effective + "?workspace=")).status_code == 422
    for other in [effective, effective + "?workspace=daily"]:
        defaults = (await owner.get(other)).json()["settings"]
        assert defaults["routing.profile"] == {
            "value": "chat",
            "source": "instance",
            "available": True,
        }
        assert defaults["connectors.enabled"]["value"] == []
        assert defaults["memory.write_scope"]["value"] is None

    assert (await owner.patch(path, json=patch, headers=headers)).status_code == 409
    repeat = (await owner.post(resource + "/bootstrap", headers=headers)).json()
    assert repeat[-1] == {**saved, "created": []}
    assert [r["key"] for r in repeat] == ["learning", "daily", "research"]
    assert (await owner.put(path + "/bots", json=roster, headers=headers)).status_code == 409
    before = (await owner.get("/v1/bots")).json()
    foreign = (await stranger.post(resource + "/bootstrap", headers=other_headers)).json()[0]
    data = {"if_version": saved["version"], "bots": [{"bot_id": foreign["bot_ids"][0]}]}
    assert (await owner.put(path + "/bots", json=data, headers=headers)).status_code == 404
    data = {
        "if_version": saved["version"],
        "settings": {"memory.read_scopes": [foreign["scope_id"]]},
    }
    assert (await owner.patch(path, json=data, headers=headers)).status_code == 404
    assert (await owner.get(resource)).json()[-1]["bot_ids"] == saved["bot_ids"]

    assert (
        await owner.post(resource, json={**new, "key": "research"}, headers=headers)
    ).status_code == 422
    created = await owner.post(resource, json=new, headers=headers)
    assert created.status_code == 201, created.text
    space = created.json()
    assert space["scope_id"].endswith("/domain:c-team") and not space["bots"]
    assert (await owner.post(resource, json=new, headers=headers)).status_code == 409
    custom = resource + "/" + space["id"]
    ids = [daily["bot_ids"][0], learning["bot_ids"][0]]
    data = {"if_version": 1, "bots": [{"bot_id": ids[0], "primary": True}, {"bot_id": ids[1]}]}
    invalid = {**data, "bots": data["bots"] * 2}
    assert (await owner.put(custom + "/bots", json=invalid, headers=headers)).status_code == 422
    added = await owner.put(custom + "/bots", json=data, headers=headers)
    assert added.status_code == 200, added.text
    first = added.json()
    assert first["bot_ids"] == ids and first["group_id"]
    assert [b["idx"] for b in first["bots"]] == [0, 1]
    assert [b["primary"] for b in first["bots"]] == [True, False]
    old_chat = "/v1/conversations/" + first["group_id"]
    assert (await owner.get(old_chat)).json()["bot_ids"] == ids
    assert (await stranger.get(old_chat)).status_code == 404
    after = {w["key"]: w for w in (await owner.get(resource)).json()}
    assert after["daily"]["version"] > daily["version"]
    assert not next(b["primary"] for b in after["daily"]["bots"] if b["bot_id"] == ids[0])
    assert after["learning"]["version"] == learning["version"]

    data = {"if_version": first["version"], "bots": [{"bot_id": ids[1]}]}
    second = (await owner.put(custom + "/bots", json=data, headers=headers)).json()
    assert second["bot_ids"] == ids[1:] and second["group_id"] == first["group_id"]
    # The same group goes on with its history; only its bots change.
    assert (await owner.get(old_chat)).json()["bot_ids"] == ids[1:]
    assert (await owner.get("/v1/bots")).json() == before
    repeated = (await owner.post(resource + "/bootstrap", headers=headers)).json()
    assert next(r for r in repeated if r["key"] == "c-team") == {**second, "created": []}
    assert (await owner.delete(custom + "?if_version=1", headers=headers)).status_code == 409
    assert (
        await owner.delete(custom + "?if_version=" + str(second["version"]), headers=headers)
    ).status_code == 204
    assert (await owner.delete(custom + "?if_version=1", headers=headers)).status_code == 404
    assert (await owner.get(old_chat)).status_code == 200
    empty = await owner.put(
        path + "/bots", json={"if_version": saved["version"], "bots": []}, headers=headers
    )
    assert empty.status_code == 200 and empty.json()["group_id"] is None
    refreshed = (await owner.post(resource + "/bootstrap", headers=headers)).json()
    assert not refreshed[-1]["bot_ids"] and refreshed[-1]["group_id"] is None
    assert len((await owner.get("/v1/bots")).json()) == 13
