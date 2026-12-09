"""The M2 chat journey: a message becomes a task that a bot answers through a provider."""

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
from mantle.substrate.providers import PostgresInstanceProviderStore
from mantle.substrate.providers_protocol import CatalogModel
from sim.provider import app as provider_app

PASSWORD = "synthetic cherry sky and sandy fields"
KEY = "synthetic-test-credential"


@pytest.mark.integration
async def test_a_message_becomes_a_task_a_bot_answers(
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
    transport = ASGITransport(app=app, client=("192.0.2.125", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=provider_app)) as simulator,
            AsyncClient(base_url=origin, transport=transport) as owner,
            asyncio.timeout(30),
        ):
            app.state.provider_http = simulator
            while (db := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            auth = PostgresAuthStore(db)

            async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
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
                stepped = await client.post(
                    "/v1/auth/step-up",
                    json={"password": PASSWORD},
                    headers={CSRF_HEADER: reply.json()["csrf_token"]},
                )
                assert stepped.status_code == 204
                return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

            headers = await login(owner, OWNER)
            await PostgresInstanceProviderStore(db).upsert_model(
                CatalogModel(
                    "openai_compat",
                    "sim-chat",
                    {"tools": True, "json": True},
                    [
                        {
                            "from": "2026-01-01T00:00:00Z",
                            "currency": "usd",
                            "input": "1",
                            "output": "2",
                        }
                    ],
                    SystemClock().now(),
                )
            )
            account = await owner.post(
                "/v1/providers",
                json={
                    "adapter": "openai_compat",
                    "label": "Simulator",
                    "base_url": "http://sim/v1",
                    "credential": KEY,
                },
                headers={**headers, "Idempotency-Key": str(UUID(int=3901))},
            )
            assert account.status_code == 201, account.text
            bot = await owner.post(
                "/v1/bots",
                json={"template": "general", "name": "Helper", "slug": "helper"},
                headers={**headers, "Idempotency-Key": str(UUID(int=3902))},
            )
            assert bot.status_code == 201, bot.text
            chat = await owner.post(
                "/v1/conversations", json={"bot_ids": [bot.json()["id"]]}, headers=headers
            )
            assert chat.status_code == 201, chat.text
            path = f"/v1/conversations/{chat.json()['id']}/messages"
            sent = await owner.post(
                path,
                json={"content": [{"type": "text", "text": "What is on my list today?"}]},
                headers={**headers, "Idempotency-Key": str(UUID(int=3903))},
            )
            assert sent.status_code == 201, sent.text
            await app.state.supervisor.wait_idle()

            messages = (await owner.get(path)).json()
            assert [m["author_kind"] for m in messages] == ["user", "bot"]
            reply = messages[1]
            assert reply["content"][0]["text"].startswith("simulated-")
            task = (await owner.get(f"/v1/tasks/{reply['task_id']}")).json()
            assert (task["status"], task["title"]) == ("done", "What is on my list today?")
            (run,) = (await owner.get(f"/v1/tasks/{task['id']}/runs")).json()
            assert run["status"] == "done" and run["summary"].startswith("simulated-")
            usage = (await owner.get("/v1/usage", params={"group_by": "model"})).json()
            # The simulator first calls the first offered tool, then answers.
            assert [(row["key"], row["requests"]) for row in usage["items"]] == [("sim-chat", 2)]
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for statement in (
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.usage_records WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.usage_hourly WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.provider_accounts WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND kind = 'agent'",
            ):
                conn.execute(statement, owners)
            conn.execute("DELETE FROM admin.models WHERE model = 'sim-chat'")
