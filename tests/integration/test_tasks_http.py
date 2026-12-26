"""Tasks and runs over HTTP."""

import asyncio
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
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.handoff_documents import PostgresHandoffDocumentStore
from mantle.substrate.handoff_documents_protocol import HandoffDocument
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_task_http_journey(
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
    # This journey checks queueing and slots, so started runs are not executed. The supervisor
    # reads this once, when it is built.
    app.state.run_bots = False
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

            assert (await owner.get("/v1/tasks")).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER, step_up=False)

            async def make_bot(client: AsyncClient, hdrs: dict[str, str], key: int) -> str:
                made = await client.post(
                    "/v1/bots",
                    json={"template": "general", "name": "Doer", "slug": "doer"},
                    headers={**hdrs, "Idempotency-Key": str(UUID(int=key))},
                )
                assert made.status_code == 201, made.text
                return str(made.json()["id"])

            bot = await make_bot(owner, headers, 3301)
            foreign_bot = await make_bot(stranger, stranger_headers, 3302)
            changed = await owner.patch(
                f"/v1/bots/{bot}", json={"version": 1, "max_concurrent_runs": 1}, headers=headers
            )
            assert changed.status_code == 200

            async def make_task(key: int, title: str, bot_id: str = bot) -> dict[str, object]:
                reply = await owner.post(
                    "/v1/tasks",
                    json={"bot_id": bot_id, "title": title},
                    headers={**headers, "Idempotency-Key": str(UUID(int=key))},
                )
                assert reply.status_code in (201, 422), reply.text
                return dict(reply.json())

            assert (
                await owner.post("/v1/tasks", json={"bot_id": bot, "title": "x"})
            ).status_code == 403
            borrowed = await make_task(3310, "Borrowed", foreign_bot)
            assert borrowed["error"]["code"] == "validation_failed"  # type: ignore[index]
            first = await make_task(3311, "First")
            second = await make_task(3312, "Second")
            first_path = f"/v1/tasks/{first['id']}"
            second_path = f"/v1/tasks/{second['id']}"
            assert (await owner.get(first_path)).json()["status"] == "running"
            assert (await owner.get(second_path)).json()["status"] == "queued"  # One slot only.
            listed = await owner.get("/v1/tasks", params={"bot": bot, "status": "queued"})
            assert [t["id"] for t in listed.json()] == [second["id"]]
            params = {"bot": bot, "active_only": "true", "limit": "1"}
            page = (await owner.get("/v1/tasks", params=params)).json()
            assert [t["id"] for t in page] == [second["id"]]
            params["cursor"] = f"{page[0]['created_at']}_{page[0]['id']}"
            older = (await owner.get("/v1/tasks", params=params)).json()
            assert [t["id"] for t in older] == [first["id"]]
            assert (await stranger.get("/v1/tasks", params=params)).json() == []
            assert (await owner.get("/v1/tasks?cursor=bad")).status_code == 422
            assert (await stranger.get(first_path)).status_code == 404
            assert (await stranger.get("/v1/tasks")).json() == []
            given = HandoffDocument(
                UUID(int=3390),
                UUID(str(first["id"])),
                "完整要求",
                "全文" * 9000,
                "untrusted",
                SystemClock().now(),
            )
            await PostgresHandoffDocumentStore(db).add(TenantContext(OWNER), given)
            (shown,) = (await owner.get(f"{first_path}/documents")).json()
            assert (shown["name"], shown["text"], shown["trust"]) == (
                given.name,
                given.body,
                "untrusted",
            )
            assert (await owner.get(f"{second_path}/documents")).json() == []
            assert (await stranger.get(f"{first_path}/documents")).status_code == 404
            async with AsyncClient(base_url=origin, transport=transport) as nobody:
                assert (await nobody.get(f"{first_path}/documents")).status_code == 401

            (run,) = (await owner.get(f"{first_path}/runs")).json()
            assert (run["attempt"], run["status"]) == (1, "running")
            assert (await stranger.get(f"/v1/runs/{run['id']}")).status_code == 404
            interrupt = await owner.post(f"/v1/runs/{run['id']}/interrupt", headers=headers)
            assert interrupt.status_code == 202
            assert (
                await stranger.post(f"/v1/runs/{run['id']}/interrupt", headers=stranger_headers)
            ).status_code == 404

            renamed = await owner.patch(
                first_path, json={"version": 2, "title": "First, renamed"}, headers=headers
            )
            assert renamed.status_code == 200, renamed.text
            stale = await owner.patch(
                first_path, json={"version": 2, "title": "x"}, headers=headers
            )
            assert stale.status_code == 409

            paused = await owner.post(f"{first_path}/pause", headers=headers)
            assert paused.json()["status"] == "paused"
            assert (await owner.get(second_path)).json()["status"] == "running"
            resumed = await owner.post(f"{first_path}/resume", headers=headers)
            assert resumed.json()["status"] == "queued"  # Waits for the slot.
            cancelled = await owner.post(f"{second_path}/cancel", headers=headers)
            assert cancelled.json()["status"] == "cancelled"
            assert (await owner.get(first_path)).json()["status"] == "running"
            again = await owner.post(f"{second_path}/resume", headers=headers)
            assert again.status_code == 409
            assert again.json()["error"]["details"]["reason"] == "invalid_transition"
            assert (
                await stranger.post(f"{first_path}/cancel", headers=stranger_headers)
            ).status_code == 404
            runs = (await owner.get(f"{first_path}/runs")).json()
            assert [(r["attempt"], r["status"]) for r in runs] == [(1, "paused"), (2, "running")]
            ended = await owner.post(f"/v1/runs/{run['id']}/interrupt", headers=headers)
            assert ended.status_code == 404

            # Two bots on one request: one card, and one button that stops everyone.
            helper = await owner.post(
                "/v1/bots",
                json={"template": "general", "name": "Helper", "slug": "helper"},
                headers={**headers, "Idempotency-Key": str(UUID(int=3303))},
            )
            chat = await owner.post(
                "/v1/conversations",
                json={"title": "Team", "bot_ids": [bot, helper.json()["id"]]},
                headers=headers,
            )
            assert chat.status_code == 201, chat.text
            store = PostgresTaskStore(db, PostgresEventLog(db, SystemClock()))
            me, team = TenantContext(OWNER), [bot, str(helper.json()["id"])]
            root, part = UUID(int=3401), UUID(int=3402)
            where = {"conversation_id": UUID(chat.json()["id"])}
            made_by = {"kind": "user", "id": str(OWNER), "team": team, "continues": None}
            now = SystemClock().now()
            await store.create(me, TaskDraft(root, UUID(bot), "写成综述", made_by, **where), now)
            handed = {
                "kind": "bot",
                "id": bot,
                "source": "bot_handoff",
                "root": str(root),
                "team": team,
                "reply_task_id": str(UUID(int=3403)),
            }
            draft = TaskDraft(part, UUID(team[1]), "核对数据", handed, parent_id=root, **where)
            await store.create(me, draft, now + timedelta(seconds=1))
            cards = f"/v1/conversations/{chat.json()['id']}/teams"
            (card,) = (await owner.get(cards)).json()
            assert (card["task_id"], card["lead"], card["members"]) == (str(root), bot, team)
            assert card["state"] == "working" and card["usage"]["requests"] == 0
            assert [(p["task_id"], p["title"]) for p in card["parts"]] == [(str(part), "核对数据")]
            work = (await owner.get(f"/v1/conversations/{chat.json()['id']}/work")).json()
            assert {row["team"] for row in work} == {str(root)}
            assert (await stranger.get(cards)).status_code == 404
            stop = f"/v1/tasks/{part}/team/stop"
            assert (await owner.post(stop)).status_code == 403
            assert (await stranger.post(stop, headers=stranger_headers)).status_code == 404
            assert (await owner.post(f"{first_path}/team/stop", headers=headers)).status_code == 404
            assert (await owner.post(stop, headers=headers)).status_code == 204
            (card,) = (await owner.get(cards)).json()
            assert (card["state"], card["parts"][0]["status"]) == ("stopped", "cancelled")
            assert (await owner.post(stop, headers=headers)).status_code == 204
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for statement in (
                "DELETE FROM public.steering_messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND kind = 'agent'",
            ):
                conn.execute(statement, owners)
