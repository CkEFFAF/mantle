"""Daily routines over HTTP: templates, one-sentence drafts, triggers that answer in a chat (D-07)."""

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
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_daily_routines_http(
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
            features=frozenset({"m1", "m2", "m5"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.125", 12345))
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

            assert (await owner.get("/v1/daily/routine-templates")).status_code == 401
            plain = await login(owner, OWNER, step_up=False)
            theirs = await login(stranger, STRANGER, step_up=True)
            templates = (await owner.get("/v1/daily/routine-templates")).json()
            assert {t["key"] for t in templates} >= {
                "morning_brief",
                "daily_report",
                "expiry_watch",
            }
            draft = await owner.post(
                "/v1/daily/routines/parse",
                json={"text": "每周五下午4点半把本周工作填进台账"},
                headers=plain,
            )
            assert draft.status_code == 200 and draft.json()["cron"] == "30 16 * * 5"
            assert (
                draft.json()["bot_slug"] == "clerk"
                and "daily.calendar.list" in draft.json()["description"]
            )
            unclear = await owner.post(
                "/v1/daily/routines/parse", json={"text": "帮我整理一下"}, headers=plain
            )
            assert unclear.status_code == 422

            spaces = (await owner.post("/v1/workspaces/bootstrap", headers=plain)).json()
            daily = next(w for w in spaces if w["key"] == "daily")
            research = next(w for w in spaces if w["key"] == "research")
            bots = (await owner.get("/v1/bots")).json()
            scheduler = next(
                b for b in bots if b["id"] in daily["bot_ids"] and b["name"] == "日程助手"
            )
            brief = next(t for t in templates if t["key"] == "morning_brief")
            definition = {
                "bot_id": scheduler["id"],
                "name": brief["name"],
                "kind": "schedule",
                "spec": {"cron": brief["cron"], "timezone": "Asia/Shanghai"},
                "task_template": {
                    "title": brief["name"],
                    "description": brief["description"],
                    "conversation_id": daily["group_id"],
                },
            }
            # Creating a routine needs a recent password check, like any trigger.
            assert (
                await owner.post("/v1/triggers", json=definition, headers=plain)
            ).status_code == 401
            stepped = await login(owner, OWNER, step_up=True)
            wrong_chat = {
                **definition,
                "task_template": {
                    **definition["task_template"],
                    "conversation_id": research["group_id"],
                },
            }
            refused = await owner.post("/v1/triggers", json=wrong_chat, headers=stepped)
            assert refused.status_code == 422  # the scheduler is not in the research chat
            made = await owner.post("/v1/triggers", json=definition, headers=stepped)
            assert made.status_code == 201, made.text
            routine = made.json()
            assert routine["task_template"]["conversation_id"] == daily["group_id"]
            assert routine["next_fire_at"] is not None
            preview = f"/v1/daily/routines/{routine['id']}/dry-run"
            trigger_path = f"/v1/triggers/{routine['id']}"
            snapshot = (await owner.get(trigger_path)).json()
            version = routine["version"]
            body = {"version": version}
            assert (await owner.post(preview, json=body)).status_code == 403
            assert (await stranger.post(preview, json=body, headers=theirs)).status_code == 404
            assert (
                await owner.post(preview, json={"version": version + 1}, headers=stepped)
            ).status_code == 409
            assert (
                await owner.post(preview, json={**body, "mode": "watch"}, headers=stepped)
            ).status_code == 422
            before_tasks = (await owner.get("/v1/tasks")).json()
            for mode in ("auto", "confirm", "step"):
                response = await owner.post(preview, json={**body, "mode": mode}, headers=stepped)
                assert response.status_code == 200
                plan = response.json()
                assert plan["id"] == routine["id"] and plan["bot_id"] == scheduler["id"]
                assert plan["conversation_id"] == daily["group_id"] and plan["mode"] == mode
                assert plan["cron"] == brief["cron"] and plan["timezone"] == "Asia/Shanghai"
                assert "description" not in plan and "instructions" not in plan
                assert [step["action"] for step in plan["steps"] if step["stop_before"]] == [
                    "send" if mode == "auto" else "confirm"
                ]
                assert response.headers["cache-control"] == "no-store"
            assert (await owner.get(trigger_path)).json() == snapshot
            assert (await owner.get(trigger_path + "/fires")).json() == []
            assert (await owner.get("/v1/tasks")).json() == before_tasks == []
            elsewhere = {**wrong_chat, "bot_id": research["bot_ids"][0]}
            other = await owner.post("/v1/triggers", json=elsewhere, headers=stepped)
            assert other.status_code == 201
            outside = f"/v1/daily/routines/{other.json()['id']}/dry-run"
            assert (await owner.post(outside, json=body, headers=stepped)).status_code == 404
            # Another account can neither see it nor point its own trigger at the owner's chat.
            assert (await stranger.get(f"/v1/triggers/{routine['id']}")).status_code == 404
            await stranger.post("/v1/workspaces/bootstrap", headers=theirs)
            their_bots = (await stranger.get("/v1/bots")).json()
            stolen = {**definition, "bot_id": their_bots[0]["id"]}
            assert (
                await stranger.post("/v1/triggers", json=stolen, headers=theirs)
            ).status_code == 422
            # Run it now: the task is created in the daily group chat.
            fired = await owner.post(f"/v1/triggers/{routine['id']}/fire", headers=stepped)
            assert fired.status_code == 201, fired.text
            task_id = fired.json()["task_id"]
            task = (await owner.get(f"/v1/tasks/{task_id}")).json()
            assert task["conversation_id"] == daily["group_id"] and task["title"] == "每日早报"
            removed = await owner.put(
                f"/v1/workspaces/{daily['id']}/bots",
                json={"if_version": daily["version"], "bots": []},
                headers=stepped,
            )
            assert removed.status_code == 200
            assert (await owner.post(preview, json=body, headers=stepped)).status_code == 404
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for sql in (
                "DELETE FROM public.trigger_fires WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.triggers WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project', 'domain')",
            ):
                conn.execute(sql, owners)
