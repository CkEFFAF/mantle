"""The M2 chat journey: a message becomes a task that a bot answers through a provider."""

import asyncio
from collections.abc import AsyncIterator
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
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.runtime.supervisor import Supervisor
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.providers import PostgresInstanceProviderStore
from mantle.substrate.providers_protocol import CatalogModel
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft
from sim.provider import app as provider_app

PASSWORD = "synthetic cherry sky and sandy fields"
KEY = "synthetic-test-credential"


@pytest.mark.integration
async def test_a_message_becomes_a_task_a_bot_answers(
    migrated_database: DatabaseUrls,
    group_db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    settings = Settings(
        database_url=SecretStr(migrated_database.app),
        database_pool_min_size=1,
        database_pool_max_size=2,
        secrets_dir=secrets,
        features=frozenset({"m1", "m2"}),
        public_url=origin,
        password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
    )
    app = create_app(settings)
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
            routed = 0
            interrupted = asyncio.Event()
            apply_route = Supervisor.apply

            async def fail_once(self, *args, **kwargs):
                nonlocal routed
                await apply_route(self, *args, **kwargs)
                routed += 1
                if routed == 1:
                    interrupted.set()
                    raise RuntimeError("routing interrupted before commit")

            monkeypatch.setattr(Supervisor, "apply", fail_once)
            payload = {"content": [{"type": "text", "text": "What is on my list today?"}]}
            keyed = {**headers, "Idempotency-Key": str(UUID(int=3903))}
            sent = await owner.post(path, json=payload, headers=keyed)
            assert sent.status_code == 201, sent.text
            assert sent.json()["trust"] == "trusted"
            assert sent.json()["provenance"] == {"kind": "user", "ref": f"user:{OWNER}"}
            await interrupted.wait()
            replay = await owner.post(path, json=payload, headers=keyed)
            assert replay.status_code == 201 and replay.headers["Idempotent-Replayed"] == "true"
            assert replay.json()["id"] == sent.json()["id"]

            while True:
                messages = (await owner.get(path)).json()
                if len(messages) >= 2 and messages[1]["status"] == "complete":
                    break
                await asyncio.sleep(0.02)
            assert routed == 2
            assert [m["author_kind"] for m in messages] == ["user", "bot"]
            reply = messages[1]
            assert reply["content"][0]["text"].startswith("simulated-")
            task_path = f"/v1/tasks/{reply['task_id']}"
            while True:
                task = (await owner.get(task_path)).json()
                if task["status"] in ("done", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.02)
            assert (task["status"], task["title"]) == ("done", "What is on my list today?")
            listed_tasks = await owner.get("/v1/tasks")
            assert [row["id"] for row in listed_tasks.json()] == [task["id"]]
            for conversation, expected in (
                (chat.json()["id"], [task["id"]]),
                (str(UUID(int=3918)), []),
            ):
                matching = await owner.get("/v1/tasks", params={"conversation": conversation})
                assert matching.status_code == 200
                assert [row["id"] for row in matching.json()] == expected
            (run,) = (await owner.get(f"/v1/tasks/{task['id']}/runs")).json()
            assert run["status"] == "done" and run["summary"].startswith("simulated-")
            assert run["tainted_by"] == [] and reply["trust"] == "internal"
            assert reply["provenance"] == {
                "kind": "bot",
                "ref": f"run:{run['id']}",
                "bot_id": run["bot_id"],
            }
            usage = (await owner.get("/v1/usage", params={"group_by": "model"})).json()
            # The simulator first calls the first offered tool, then answers.
            assert [(row["key"], row["requests"]) for row in usage["items"]] == [("sim-chat", 2)]
            other_bot = await owner.post(
                "/v1/bots",
                json={"template": "general", "name": "Backup", "slug": "backup"},
                headers={**headers, "Idempotency-Key": str(UUID(int=3904))},
            )
            assert other_bot.status_code == 201
        await _restart_with_an_expired_run(
            settings,
            group_db,
            monkeypatch,
            UUID(bot.json()["id"]),
            UUID(other_bot.json()["id"]),
            UUID(chat.json()["id"]),
        )
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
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


async def _restart_with_an_expired_run(
    settings: Settings,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    first_bot: UUID,
    other_bot: UUID,
    chat: UUID,
) -> None:
    ctx = TenantContext(OWNER)
    clock = SystemClock()
    events = PostgresEventLog(database, clock)
    tasks = PostgresTaskStore(database, events)
    messages = PostgresConversationStore(database, events)
    before_outage = clock.now() - timedelta(seconds=31)
    restored = await tasks.create(
        ctx,
        TaskDraft(UUID(int=3910), first_bot, "Continue the review", {}, conversation_id=chat),
        before_outage,
    )
    abandoned = await tasks.start_next(ctx, first_bot, UUID(int=3911), before_outage, user_limit=1)
    assert abandoned is not None
    lease = await tasks.claim_run(ctx, abandoned.id, before_outage)
    assert lease is not None
    async with database.unit_of_work(ctx, None) as work, asyncio.timeout(2):
        guarded = await tasks.check_lease(ctx, lease, before_outage, work=work)
        reference = await messages.post(
            ctx,
            MessageDraft(
                UUID(int=3914),
                chat,
                "user",
                ctx.user_id,
                "user",
                [{"type": "text", "text": "Continue with the notes"}],
                "Continue with the notes",
                task_id=restored.id,
            ),
            before_outage,
        )
        assert guarded and reference.task_id == restored.id
    await tasks.checkpoint(
        ctx,
        lease.id,
        {"completed_tools": ["records.query: Previously read the agenda"]},
        None,
        fence=(lease, before_outage),
    )
    partial = await messages.post(
        ctx,
        MessageDraft(
            UUID(int=3912),
            chat,
            "bot",
            first_bot,
            "assistant",
            [],
            "",
            status="streaming",
            task_id=restored.id,
            run_id=lease.id,
        ),
        before_outage,
    )
    await messages.append_stream(ctx, partial.id, "Abandoned partial reply")
    urgent = await tasks.create(
        ctx,
        TaskDraft(UUID(int=3913), other_bot, "Urgent follow-up", {}, priority=10),
        before_outage,
    )
    calls: list[ModelCall] = []

    async def resume(
        self: RouterCaller, ctx: TenantContext, call: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        calls.append(call)
        yield ModelPiece("done", reply=ModelReply("Recovered", (), "scripted"))

    monkeypatch.setattr(RouterCaller, "stream", resume)
    replacement = create_app(settings)
    replacement.state.task_user_limit = 1
    async with replacement.router.lifespan_context(replacement), asyncio.timeout(15):
        while True:
            runs = await tasks.runs(ctx, restored.id)
            other = await tasks.runs(ctx, urgent.id)
            if (
                len(runs) == 2
                and runs[-1].status == "done"
                and other
                and other[-1].status == "done"
            ):
                break
            await asyncio.sleep(0.02)
        assert [(run.attempt, run.status, run.lease_epoch) for run in runs] == [
            (1, "lost", 0),
            (2, "done", 1),
        ]
        assert [call.bot_id for call in calls] == [other_bot, first_bot]
        assert any("Previously read the agenda" in part.content for part in calls[-1].messages)
        failed = await messages.get_message(ctx, partial.id)
        assert failed is not None and failed.status == "failed"
