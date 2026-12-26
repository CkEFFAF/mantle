"""Role templates and bots over HTTP."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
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
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database

PASSWORD = "synthetic cherry sky and sandy fields"


class _OneAnswer:
    """A router whose model always says the same."""

    def __init__(self, text: str) -> None:
        self._text = text

    async def stream(self, ctx: object, route: object) -> AsyncIterator[SimpleNamespace]:
        response = SimpleNamespace(
            content=self._text, tool_calls=(), reasoning="", finish_reason="stop"
        )
        routed = SimpleNamespace(response=response, model="sim", trust="internal")
        yield SimpleNamespace(kind="done", text="", routed=routed)


@pytest.mark.integration
async def test_bot_http_journey(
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

            assert (await owner.get("/v1/bots")).status_code == 401
            assert (await owner.get(f"/v1/bots/{OWNER}/capabilities")).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER, step_up=False)
            templates = (await owner.get("/v1/role-templates")).json()
            assert len(templates) == 8 and {t["role"] for t in templates} >= {"coding@1"}

            project = await owner.post(
                "/v1/scopes",
                json={"parent": f"user:{OWNER}", "kind": "project", "slug": "thesis"},
                headers={**headers, "Idempotency-Key": str(UUID(int=3090))},
            )
            assert project.status_code == 201, project.text
            project_id = project.json()["id"]

            def create(key: int, **changes: object) -> dict[str, object]:
                return {
                    "json": {
                        "template": "research",
                        "name": "Scout",
                        "slug": "scout",
                        "projects": [project_id],
                        **changes,
                    },
                    "headers": {**headers, "Idempotency-Key": str(UUID(int=key))},
                }

            draft = "/v1/bots/draft"
            async with AsyncClient(base_url=origin, transport=transport) as nobody:
                assert (await nobody.post(draft, json={"prompt": "帮我审稿"})).status_code == 401
            assert (await owner.post(draft, json={"prompt": "帮我审稿"})).status_code == 403
            assert (
                await owner.post(draft, json={"prompt": " "}, headers=headers)
            ).status_code == 422
            offline = await owner.post(draft, json={"prompt": "帮我审稿"}, headers=headers)
            assert offline.status_code == 503  # No model account yet.
            assert offline.json()["error"]["details"] == {"reason": "unavailable"}
            plan = {
                "name": "审稿人",
                "template": "research",
                "instructions": "投稿前审阅",
                "workspace": "nowhere",
            }
            app.state.model_router = _OneAnswer(json.dumps(plan))
            drafted = await owner.post(draft, json={"prompt": "帮我审稿"}, headers=headers)
            assert drafted.status_code == 200, drafted.text
            assert drafted.json()["template"] == "research" and not drafted.json()["workspace"]
            assert (await owner.get("/v1/bots")).json() == []
            del app.state.model_router

            for key, changes in (
                (3091, {"template": "missing"}),
                (3092, {"projects": [f"user:{OWNER}"]}),
                (3093, {"projects": [f"user:{STRANGER}/project:x"]}),
                (3094, {"slug": "Not OK"}),
            ):
                bad = await owner.post("/v1/bots", **create(key, **changes))  # type: ignore[arg-type]
                assert bad.status_code == 422, changes
            made = await owner.post("/v1/bots", **create(3095))  # type: ignore[arg-type]
            assert made.status_code == 201, made.text
            bot = made.json()
            assert bot["role"] == "research@1" and bot["projects"] == [project_id]
            assert bot["scope_id"] == f"user:{OWNER}/agent:scout"
            assert bot["avatar_color"].startswith("#")
            replay = await owner.post("/v1/bots", **create(3095))  # type: ignore[arg-type]
            assert replay.status_code == 201 and replay.json()["id"] == bot["id"]
            taken = await owner.post("/v1/bots", **create(3096))  # type: ignore[arg-type]
            assert taken.status_code == 409
            assert taken.json()["error"]["details"]["reason"] == "slug_taken"

            path = f"/v1/bots/{bot['id']}"
            report = path + "/capabilities"
            assert (await stranger.get(report)).status_code == 404
            assert (await owner.get("/v1/bots/not-a-uuid/capabilities")).status_code == 422
            data = await owner.get(report)
            assert data.status_code == 200 and data.headers["Cache-Control"] == "no-store"
            preview = data.json()
            assert preview["bot_id"] == bot["id"] and preview["version"] == bot["version"]
            assert preview["status"] == "active" and preview["executor"]["profile"] == "chat"
            # No M5 policy engine in this fixture. Don't imply an authorization.
            assert preview["permissions"] == {} and preview["memory"]["scopes"] == []
            assert preview["memory"]["private_count"] == 0
            assert preview["devices"] == [] and preview["duties"] == []
            assert preview["connectors"] is None and preview["skills"] == []
            assert any(t["name"] == "ask_user" for t in preview["tools"])
            assert not {"instructions", "model_profiles", "runtime"} & preview.keys()
            assert (await owner.get(path)).json()["id"] == bot["id"]
            assert (await stranger.get(path)).status_code == 404
            assert (await stranger.get("/v1/bots")).json() == []
            changed = await owner.patch(
                path, json={"version": 1, "name": "Scout II", "max_concurrent_runs": 2, "style": " 简短 "},
                headers=headers,
            )  # fmt: skip
            assert changed.status_code == 200 and changed.json()["version"] == 2
            assert changed.json()["style"] == "简短"
            stale = await owner.patch(path, json={"version": 1, "name": "x"}, headers=headers)
            assert stale.status_code == 409
            foreign = await stranger.patch(
                path, json={"version": 2, "name": "Mine"}, headers=stranger_headers
            )
            assert foreign.status_code == 404

            mode = {"version": 2, "preset": "custom", "rules": [
                {"class": "files.write", "decision": "allow"}
            ]}  # fmt: skip
            assert (await owner.put(f"{path}/permission-mode", json=mode)).status_code == 403
            relaxed = await owner.put(f"{path}/permission-mode", json=mode, headers=headers)
            assert relaxed.status_code == 200, relaxed.text
            assert relaxed.json()["permission_mode"]["rules"][0]["class"] == "files.write"
            not_recent = await stranger.put(
                f"{path}/permission-mode", json=mode, headers=stranger_headers
            )
            assert not_recent.status_code == 401

            trust = f"{path}/full-trust"
            assert (await owner.put(trust, json={"on": True})).status_code == 403
            assert (
                await stranger.put(trust, json={"on": True}, headers=stranger_headers)
            ).status_code == 401
            assert (await owner.put(trust, json={"on": 2}, headers=headers)).status_code == 422
            unknown_bot = f"/v1/bots/{UUID(int=3299)}/full-trust"
            missing = await owner.put(unknown_bot, json={"on": True}, headers=headers)
            assert missing.status_code == 404
            for on, preset in ((True, "full_trust"), (False, "ask_for_risky")):
                turned = await owner.put(trust, json={"on": on}, headers=headers)
                assert turned.status_code == 200, turned.text
                assert turned.json()["permission_mode"]["preset"] == preset
                assert turned.json()["permission_mode"]["rules"][0]["class"] == "files.write"
                assert turned.json()["version"] == relaxed.json()["version"]

            paused = await owner.post(f"{path}/pause", headers=headers)
            assert paused.json()["status"] == "paused"
            inactive = (await owner.get(report)).json()
            assert inactive["status"] == "paused"
            assert inactive["permissions"] == {}
            resumed = await owner.post(f"{path}/resume", headers=headers)
            assert resumed.json()["status"] == "active"
            assert (
                await stranger.post(f"{path}/pause", headers=stranger_headers)
            ).status_code == 404
            legacy = {"kind": "native"}
            assert resumed.json()["executor"] == dict(legacy, profile="chat")
            version = resumed.json()["version"]
            selection = {"kind": "native", "profile": "quality"}
            settings = {"version": version, "executor": selection}
            ambiguous = await owner.patch(
                path, json=dict(settings, runtime=legacy), headers=headers
            )
            assert ambiguous.status_code == 422
            unknown = {
                "kind": "local_agent",
                "agent": "codex",
                "device_id": str(UUID(int=3203)),
                "cwd": "/lab",
            }
            hidden = await owner.patch(path, json=dict(settings, executor=unknown), headers=headers)
            assert hidden.status_code == 404
            switched = await owner.patch(path, json=settings, headers=headers)
            assert switched.status_code == 200, switched.text
            assert switched.json()["executor"] == selection
            assert (await owner.get(report)).json()["executor"]["profile"] == "quality"
            assert (await owner.get(path)).json()["executor"] == selection
            assert (await owner.patch(path, json=settings, headers=headers)).status_code == 409
            old_client = await owner.patch(
                path, json={"version": version + 1, "runtime": legacy}, headers=headers
            )
            assert old_client.json()["executor"] == dict(legacy, profile="chat")
            fresh = create(3204, slug="writer", executor=selection)
            first = await owner.post("/v1/bots", **fresh)  # type: ignore[arg-type]
            duplicate = await owner.post("/v1/bots", **fresh)  # type: ignore[arg-type]
            assert first.status_code == 201 and first.json()["executor"] == selection
            assert duplicate.json() == first.json()

            mount = {"builtin": "mantle-research", "pinned": True}
            skill_edit = {"version": old_client.json()["version"], "skills": [mount]}
            assert (
                await stranger.patch(path, json=skill_edit, headers=stranger_headers)
            ).status_code == 404
            for invalid, code in (
                ([mount, mount], 422),
                ([{"skill_id": str(UUID(int=9898))}], 404),
                ([{"builtin": "unknown"}], 404),
                ([{}], 422),
                ([dict(mount, pinned="false")], 422),
            ):
                failed = await owner.patch(
                    path, json=dict(skill_edit, skills=invalid), headers=headers
                )
                assert failed.status_code == code
            attached = await owner.patch(path, json=skill_edit, headers=headers)
            assert attached.status_code == 200
            assert attached.json()["skills"] == [dict(mount, skill_id=None)]
            assert (await owner.get(report)).json()["skills"] == [
                {"name": "mantle-research", "source": "builtin", "pinned": True}
            ]
            assert (await owner.get(path)).json()["skills"] == attached.json()["skills"]
            assert (await owner.patch(path, json=skill_edit, headers=headers)).status_code == 409
            cleared = await owner.patch(
                path, json={"version": attached.json()["version"], "skills": []}, headers=headers
            )
            assert cleared.status_code == 200 and not cleared.json()["skills"]
            assert (await owner.get(report)).json()["skills"] == []

            # Built-in tools, one by one: a default can be taken away and given back.
            async def switch(**tools: bool) -> list[str]:
                now = (await owner.get(path)).json()["version"]
                done = await owner.patch(
                    path,
                    json={"version": now, "tool_switches": {k.replace("_", "."): v for k, v in tools.items()}},
                    headers=headers,
                )  # fmt: skip
                assert done.status_code == 200, done.text
                listed = (await owner.get(report)).json()
                on = {t["name"] for t in listed["switches"] if t["enabled"]}
                assert on == {t["name"] for t in listed["tools"]}
                return sorted(on)

            before = (await owner.get(path)).json()["tools"]
            offered = await switch(device_run=False, records_put=True)
            assert "device.run" not in offered and "records.put" in offered
            assert "-device.run" in (await owner.get(path)).json()["tools"]
            assert "device.run" in await switch(device_run=True, records_put=False)
            assert (await owner.get(path)).json()["tools"] == before
            revision = (await owner.get(path)).json()["version"]
            for name in ("research.idea.create", "nothing", "-device.run"):
                refused = await owner.patch(
                    path, json={"version": revision, "tool_switches": {name: True}}, headers=headers
                )
                assert refused.status_code == 422

            # Research proposals require a fresh confirmation. No generic tool grants.
            grants = {"version": revision, "research_tools": ["research.idea.create"]}
            assert (
                await stranger.patch(path, json=grants, headers=stranger_headers)
            ).status_code == 404
            for tools in (["device.run"], ["research.idea.create"] * 2):
                response = await owner.patch(
                    path, json=dict(grants, research_tools=tools), headers=headers
                )
                assert response.status_code == 422
            issued = await owner.patch(path, json=grants, headers=headers)
            assert issued.status_code == 200
            assert issued.json()["tools"] == [*cleared.json()["tools"], "research.idea.create"]
            assert (await owner.patch(path, json=grants, headers=headers)).status_code == 409
            renewed = await login(owner, OWNER, step_up=False)
            revoke = {"version": revision + 1, "research_tools": []}
            assert (await owner.patch(path, json=revoke, headers=renewed)).status_code == 401
            renewed = await login(owner, OWNER)
            removed = await owner.patch(path, json=revoke, headers=renewed)
            assert removed.status_code == 200 and removed.json()["tools"] == cleared.json()["tools"]
            opt_in = {"version": removed.json()["version"], "propose_shared": True}
            fresh = await login(owner, OWNER, step_up=False)
            assert (await owner.patch(path, json=opt_in, headers=fresh)).status_code == 401
            assert (
                await stranger.patch(path, json=opt_in, headers=stranger_headers)
            ).status_code == 404
            fresh = await login(owner, OWNER)
            granted = await owner.patch(path, json=opt_in, headers=fresh)
            assert granted.status_code == 200
            assert granted.json()["tools"] == [*removed.json()["tools"], "memory.propose_shared"]
            # Studio edits the profile only. A fresh browser session can edit text without
            # stepping up, but must supply its own CSRF token and the observed revision.
            basic = await login(owner, OWNER, step_up=False)
            profile = {
                "version": granted.json()["version"],
                "name": "研究伙伴",
                "instructions": "先给出处。\n再给结论。",
            }
            assert (await owner.patch(path, json=profile)).status_code == 403
            assert (
                await stranger.patch(path, json=profile, headers=stranger_headers)
            ).status_code == 404
            saved = await owner.patch(path, json=profile, headers=basic)
            assert saved.status_code == 200
            assert (await owner.patch(path, json=profile, headers=basic)).status_code == 409
            reloaded = (await owner.get(path)).json()
            assert reloaded == saved.json()
            assert reloaded["version"] == granted.json()["version"] + 1
            assert reloaded["name"] == profile["name"]
            assert reloaded["instructions"] == profile["instructions"]
            for field in (
                "role",
                "slug",
                "projects",
                "scope_id",
                "tools",
                "skills",
                "permission_mode",
                "runtime",
                "allowed_devices",
                "model_profiles",
                "notify",
            ):
                assert reloaded[field] == granted.json()[field]
            assert (await stranger.get(path)).status_code == 404
            fresh = await login(owner, OWNER)
            revoked = await owner.patch(
                path,
                json={"version": reloaded["version"], "propose_shared": False},
                headers=fresh,
            )
            assert revoked.status_code == 200 and revoked.json()["tools"] == cleared.json()["tools"]
            issued_token = await owner.post(
                "/v1/tokens",
                headers=fresh,
                json={
                    "name": "Read bots",
                    "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                    "grants": [{"scope_pattern": f"user:{OWNER}", "ops": ["bots.read"]}],
                },
            )
            assert issued_token.status_code == 201
            bearer = {"Authorization": "Bearer " + issued_token.json()["token"]}
            assert (await owner.get(path, headers=bearer)).status_code == 200
            assert (await owner.get(report, headers=bearer)).status_code == 401
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            conn.execute("DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project')",
                owners,
            )
