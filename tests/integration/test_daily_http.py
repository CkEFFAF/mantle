"""Daily planner and inbox over HTTP: auth, CSRF, cross-account, validation, success (D-02, D-05)."""

import asyncio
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
from mantle.core.protocol import JsonObject
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.captures import PostgresCaptureStore
from mantle.substrate.captures_protocol import Capture, CaptureSource
from mantle.substrate.database import Database

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_daily_inbox_http(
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
    transport = ASGITransport(app=app, client=("192.0.2.123", 12345))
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

            assert (await owner.get("/v1/daily/captures")).status_code == 401
            assert (await owner.get("/v1/daily/route-rules")).status_code == 401
            headers = await login(owner, OWNER, step_up=False)
            theirs = await login(stranger, STRANGER, step_up=False)
            store = PostgresCaptureStore(db)
            now = app.state.daily_clock.now()

            async def offer(n: int, kind: str, proposal: JsonObject) -> str:
                made = await store.add_capture(
                    TenantContext(OWNER),
                    Capture(
                        UUID(int=0x0190_0000_0000_7000_8000_0000_0005_5000 + n),
                        kind,  # type: ignore[arg-type]
                        f"捕获 {n}",
                        proposal,
                        CaptureSource("conversation", "c-1", "和研究伙伴的对话"),
                        dedupe_key=f"http-{n}",
                    ),
                    now,
                )
                return str(made.id)

            todo_id = await offer(1, "todo", {"title": "交台账", "due": "2026-12-25"})
            event_id = await offer(2, "event", {"title": "组会", "start": "2026-12-21T15:00"})
            assert [c["id"] for c in (await owner.get("/v1/daily/captures")).json()] == [
                event_id,
                todo_id,
            ]
            overview = (await owner.get("/v1/daily/overview?tz=Asia/Shanghai")).json()
            assert overview["inbox_pending"] == 2
            # CSRF, then another account, then validation, then success.
            path = f"/v1/daily/captures/{todo_id}/accept"
            assert (await owner.post(path, json={"version": 1})).status_code == 403
            assert (
                await stranger.post(path, json={"version": 1}, headers=theirs)
            ).status_code == 404
            assert (await stranger.get("/v1/daily/captures")).json() == []
            bad = await owner.post(path, json={"version": 0}, headers=headers)
            assert bad.status_code == 422
            bad = await owner.post(path, json={"version": 1, "tz": "Mars/Base"}, headers=headers)
            assert bad.status_code == 422
            bad = await owner.post(
                path, json={"version": 1, "proposal": {"title": ""}}, headers=headers
            )
            assert bad.status_code == 422
            done = await owner.post(
                path, json={"version": 1, "tz": "Asia/Shanghai"}, headers=headers
            )
            assert done.status_code == 200, done.text
            assert done.json()["capture"]["state"] == "accepted"
            todos = (await owner.get("/v1/daily/todos")).json()
            assert [t["title"] for t in todos] == ["交台账"]
            assert (await owner.post(path, json={"version": 3}, headers=headers)).status_code == 409
            undo = await owner.post(
                f"/v1/daily/captures/{todo_id}/undo", json={"version": 3}, headers=headers
            )
            assert undo.status_code == 200 and undo.json()["state"] == "dismissed"
            assert (await owner.get("/v1/daily/todos")).json() == []
            edited_id = await offer(4, "todo", {"title": "原始待办", "priority": 2})
            edit_path = f"/v1/daily/captures/{edited_id}/accept"
            edit = {
                "version": 1,
                "proposal": {"title": "核对账目", "priority": 1, "due": "2026-12-25"},
            }
            assert (await stranger.post(edit_path, json=edit, headers=theirs)).status_code == 404
            assert (await owner.get("/v1/daily/todos")).json() == []
            saved = await owner.post(edit_path, json=edit, headers=headers)
            assert saved.status_code == 200
            accepted = saved.json()["capture"]
            assert accepted["state"] == "edited" and accepted["proposal"] == edit["proposal"]
            assert (await owner.post(edit_path, json=edit, headers=headers)).status_code == 409
            edited = (await owner.get("/v1/daily/todos")).json()
            assert [(t["title"], t["priority"], t["due_kind"]) for t in edited] == [
                ("核对账目", 1, "date")
            ]
            assert (await stranger.get("/v1/daily/todos")).json() == []
            assert (
                await owner.post(
                    f"/v1/daily/captures/{edited_id}/undo",
                    json={"version": accepted["version"]},
                    headers=headers,
                )
            ).status_code == 200
            gone = await owner.post(
                f"/v1/daily/captures/{event_id}/dismiss",
                json={"version": 1, "ignore_similar": True},
                headers=headers,
            )
            assert gone.status_code == 200 and gone.json()["state"] == "dismissed"

            rules = (await owner.get("/v1/daily/route-rules")).json()
            builtin = next(r for r in rules if r["builtin"] == "explicit_note")
            ignore = next(r for r in rules if r["action"] == "ignore")
            assert ignore["match"]["kind"] == "event"
            refused = await owner.delete(f"/v1/daily/route-rules/{builtin['id']}", headers=headers)
            assert refused.status_code == 422
            off = await owner.patch(
                f"/v1/daily/route-rules/{builtin['id']}",
                json={"version": builtin["version"], "enabled": False},
                headers=headers,
            )
            assert off.status_code == 200 and off.json()["enabled"] is False
            risky = await owner.post(
                "/v1/daily/route-rules",
                json={"match": {"kind": "event"}, "action": "auto_accept"},
                headers=headers,
            )
            assert risky.status_code == 422
            assert (
                await stranger.delete(f"/v1/daily/route-rules/{ignore['id']}", headers=theirs)
            ).status_code == 404
            assert (
                await owner.delete(f"/v1/daily/route-rules/{ignore['id']}", headers=headers)
            ).status_code == 204
            # Planner routes: quick add for the owner, invisible to the stranger.
            made = await owner.post(
                "/v1/daily/quick-add",
                json={"text": "明天下午3点 组会", "tz": "Asia/Shanghai"},
                headers=headers,
            )
            assert made.status_code == 201 and made.json()["kind"] == "event"
            event = made.json()["event"]
            assert (
                await stranger.delete(f"/v1/daily/events/{event['id']}", headers=theirs)
            ).status_code == 404
            assert (
                await owner.delete(f"/v1/daily/events/{event['id']}", headers=headers)
            ).status_code == 204
            # Goals: risk read-out, weekly check-ins, asking the scheduler (DS-2).
            goal = await owner.post(
                "/v1/daily/goals",
                json={"title": "完成论文并投稿", "due": "2027-01-30"},
                headers=headers,
            )
            assert goal.status_code == 201, goal.text
            gid = goal.json()["id"]
            stone = await owner.post(
                f"/v1/daily/goals/{gid}/milestones",
                json={"title": "消融实验", "due": "2027-01-10", "progress": 0.2},
                headers=headers,
            )
            assert stone.status_code == 201, stone.text
            listed = (await owner.get("/v1/daily/goals?tz=Asia/Shanghai")).json()
            assert listed[0]["days_left"] is not None and listed[0]["expected_progress"] is not None
            week = await owner.put(
                "/v1/daily/checkins/2026-12-14", json={"text": "推进了消融实验"}, headers=headers
            )
            assert week.status_code == 200
            assert (
                await owner.put(
                    "/v1/daily/checkins/2026-12-15", json={"text": "x"}, headers=headers
                )
            ).status_code == 422
            assert (await stranger.get("/v1/daily/checkins")).json() == []
            spaces = (await owner.post("/v1/workspaces/bootstrap", headers=headers)).json()
            daily = next(w for w in spaces if w["key"] == "daily")
            rules_path = "/v1/daily/route-rules"
            match = {"kind": "todo", "source_kind": "conversation", "bot_id": daily["bot_ids"][0]}
            rule_body = {"action": "auto_accept", "match": match}
            assert (
                await stranger.post(rules_path, json=rule_body, headers=theirs)
            ).status_code == 404
            other_bot = next(b for w in spaces for b in w["bot_ids"] if b not in daily["bot_ids"])
            wrong = {"action": "ignore", "match": {**match, "bot_id": other_bot}}
            assert (await owner.post(rules_path, json=wrong, headers=headers)).status_code == 404
            created = await owner.post(rules_path, json=rule_body, headers=headers)
            assert created.status_code == 201 and created.json()["match"] == match
            rule_path = rules_path + "/" + created.json()["id"]
            patch = {"version": 1, "enabled": False}
            assert (await stranger.patch(rule_path, json=patch, headers=theirs)).status_code == 404
            assert (
                await owner.patch(rule_path, json={**patch, **wrong}, headers=headers)
            ).status_code == 404
            assert (await owner.patch(rule_path, json=patch, headers=headers)).status_code == 200
            assert (await owner.patch(rule_path, json=patch, headers=headers)).status_code == 409
            assert (
                await owner.delete(rule_path + "?version=1", headers=headers)
            ).status_code == 409
            assert (
                await owner.delete(rule_path + "?version=0", headers=headers)
            ).status_code == 422
            reloaded = (await owner.get(rules_path)).json()
            assert not next(r["enabled"] for r in reloaded if r["id"] == created.json()["id"])
            assert (
                await owner.delete(rule_path + "?version=2", headers=headers)
            ).status_code == 204
            assert not any(
                r["id"] == created.json()["id"] for r in (await owner.get(rules_path)).json()
            )
            invalid = await owner.patch(
                rules_path + "/" + builtin["id"],
                headers=headers,
                json={"version": 2, "target": {"private": True}},
            )
            assert invalid.status_code == 422
            ask = {
                "kind": "split",
                "milestone_id": stone.json()["id"],
                "bot_id": daily["bot_ids"][0],
                "conversation_id": daily["group_id"],
            }
            assert (
                await stranger.post(f"/v1/daily/goals/{gid}/ask", json=ask, headers=theirs)
            ).status_code == 404
            wrong = {**ask, "milestone_id": str(UUID(int=5))}
            assert (
                await owner.post(f"/v1/daily/goals/{gid}/ask", json=wrong, headers=headers)
            ).status_code == 404
            asked = await owner.post(f"/v1/daily/goals/{gid}/ask", json=ask, headers=headers)
            assert asked.status_code == 201, asked.text
            task = (await owner.get(f"/v1/tasks/{asked.json()['task_id']}")).json()
            assert "消融实验" in task["description"] and "daily.capture" in task["description"]
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for sql in (
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project', 'domain')",
                "DELETE FROM public.daily_goal_checkins WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.daily_goals WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.daily_captures WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.daily_route_rules WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.daily_todos WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.daily_events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(sql, owners)
