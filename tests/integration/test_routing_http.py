"""Personal routing profiles over HTTP."""

import asyncio
import json
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient, MockTransport, Request, Response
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
from mantle.core.trust import origin as content_origin
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller, process_router
from mantle.runtime.model import LocalModelUnavailable, Message, ModelCall
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

PASSWORD = "synthetic cherry sky and sandy fields"
HOSTED_SETTING = "/v1/routing/background/hosted-fallback"
BACKGROUND_STATUS = "/v1/routing/background/status"
HOSTED_MODEL = "test-mantle-hosted-budget-2026-01-01"


@pytest.mark.integration
@pytest.mark.parametrize("m3", (False, True), ids=("m2", "m3"))
async def test_routing_http_journey(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path, m3: bool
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
            features=frozenset({"m1", "m2", "m3"} if m3 else {"m1", "m2"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.121", 12345))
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

            assert (await owner.get("/v1/routing")).status_code == 401
            assert (await owner.get(HOSTED_SETTING)).status_code == 401
            assert (await owner.get(BACKGROUND_STATUS)).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER)
            binding = {
                "account_id": str(UUID(int=2950)),
                "model": "sim-chat",
                "conditions": {"avoid_peak": True, "min_quota_headroom": "10"},
            }
            body = {"bindings": [binding]}
            assert (await owner.put("/v1/routing/chat", json=body)).status_code == 403
            created = await owner.put("/v1/routing/chat", json=body, headers=headers)
            assert created.status_code == 200, created.text
            assert created.json()["version"] == 1
            assert created.json()["bindings"][0]["conditions"]["avoid_peak"] is True
            again = await owner.put("/v1/routing/chat", json=body, headers=headers)
            assert again.status_code == 409
            assert again.json()["error"]["details"]["current_version"] == 1
            replaced = await owner.put(
                "/v1/routing/chat", json={**body, "version": 1}, headers=headers
            )
            assert replaced.json()["version"] == 2
            for bad_body in (
                {"bindings": []},
                {"bindings": [{**binding, "extra": 1}]},
                {"bindings": [{**binding, "conditions": {"capabilities": ["magic"]}}]},
                {"bindings": [{**binding, "model": "bad model"}]},
            ):
                bad = await owner.put("/v1/routing/chat", json=bad_body, headers=headers)
                assert bad.status_code == 422, bad_body
            assert (
                await owner.put("/v1/routing/Not-OK", json=body, headers=headers)
            ).status_code == 422
            assert [p["profile"] for p in (await owner.get("/v1/routing")).json()] == ["chat"]
            assert (await stranger.get("/v1/routing")).json() == []
            foreign = await stranger.delete("/v1/routing/chat", headers=stranger_headers)
            assert foreign.status_code == 404
            deleted = await owner.delete("/v1/routing/chat", headers=headers)
            assert deleted.status_code == 204
            assert (await owner.get("/v1/routing")).json() == []
            if m3:
                with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
                    conn.execute("UPDATE auth.users SET is_admin = true WHERE id = %s", (OWNER,))
                await _exercise_hosted_setting(app, db, owner, stranger, headers, stranger_headers)
            else:
                assert (await owner.get(HOSTED_SETTING)).json()["available"] is False
                disabled = await owner.put(
                    HOSTED_SETTING, json={"selection": None, "version": 0}, headers=headers
                )
                assert disabled.status_code == 404
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.routing_profiles WHERE owner_id = ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )
            conn.execute(
                "DELETE FROM public.hosted_model_reservations WHERE owner_id = %s", (OWNER,)
            )
            conn.execute(
                "DELETE FROM public.hosted_model_preferences WHERE owner_id = %s", (OWNER,)
            )
            conn.execute("DELETE FROM public.provider_accounts WHERE owner_id = %s", (OWNER,))
            conn.execute("DELETE FROM public.usage_records WHERE owner_id = %s", (OWNER,))
            conn.execute("DELETE FROM public.usage_hourly WHERE owner_id = %s", (OWNER,))
            conn.execute("DELETE FROM admin.jobs WHERE owner_id = %s", (OWNER,))
            conn.execute("DELETE FROM public.summaries WHERE owner_id = %s", (OWNER,))
            conn.execute("DELETE FROM public.messages WHERE owner_id = %s", (OWNER,))
            conn.execute("DELETE FROM public.conversations WHERE owner_id = %s", (OWNER,))
            conn.execute(
                "DELETE FROM admin.models WHERE adapter = 'openai' AND model = %s", (HOSTED_MODEL,)
            )


async def _exercise_hosted_setting(
    app: FastAPI,
    db: Database,
    owner: AsyncClient,
    stranger: AsyncClient,
    headers: dict[str, str],
    stranger_headers: dict[str, str],
) -> None:
    catalog_path = f"/admin/v1/models/openai/{HOSTED_MODEL}"
    pricing = {
        "json": True,
        "hosted_fallback": {"context_tokens": 128_000, "input_usd": "1", "output_usd": "2"},
    }
    assert (
        await stranger.put(catalog_path, json=pricing, headers=stranger_headers)
    ).status_code == 403
    assert (
        await owner.put("/admin/v1/models/openai/alias", json=pricing, headers=headers)
    ).status_code == 422
    assert (await owner.put(catalog_path, json=pricing, headers=headers)).status_code == 204
    created = await owner.post(
        "/v1/providers",
        json={"adapter": "openai", "label": "Fixture", "credential": "fixture-provider-auth"},
        headers={**headers, "Idempotency-Key": str(UUID(int=2910))},
    )
    assert created.status_code == 201, created.text
    binding = {"account_id": created.json()["id"], "model": HOSTED_MODEL}
    enabled = {"selection": binding, "version": 0}
    initial = (await owner.get(HOSTED_SETTING)).json()
    assert initial["selection"] is None and initial["candidates"] == [binding]
    assert initial["daily_limit_microusd"] == 500_000
    assert (await owner.put(HOSTED_SETTING, json=enabled)).status_code == 403
    assert (await owner.put(HOSTED_SETTING, json={}, headers=headers)).status_code == 422
    assert (await stranger.get(HOSTED_SETTING)).json()["candidates"] == []
    assert (
        await stranger.put(HOSTED_SETTING, json=enabled, headers=stranger_headers)
    ).status_code == 404

    calls: list[Request] = []

    def mocked(request: Request) -> Response:
        calls.append(request)
        assert request.url.host == "api.openai.com"
        payload = json.loads(request.content)
        assert payload["max_completion_tokens"] == 1_600
        assert "Fixture transcript" in payload["messages"][1]["content"]
        return Response(
            200,
            json={
                "model": HOSTED_MODEL,
                "choices": [{"message": {"content": "A stored summary"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            },
        )

    caller = RouterCaller(process_router(app, db))
    ctx = TenantContext(OWNER)
    summary = ModelCall(
        "summarize",
        (Message("user", "Fixture transcript"),),
        max_output_tokens=200,
        background=True,
    )
    async with AsyncClient(transport=MockTransport(mocked)) as cloud:
        app.state.provider_http = cloud
        try:
            with pytest.raises(LocalModelUnavailable):
                _ = [piece async for piece in caller.stream(ctx, summary)]
            waiting = await owner.get(BACKGROUND_STATUS)
            assert waiting.headers["Cache-Control"] == "no-store"
            assert waiting.json() == [
                {
                    "profile": name,
                    "source": "none",
                    "problem": None,
                    "waiting": left,
                    "waiting_memories": left,
                }
                for name, left in (("embed", 0), ("distill", None), ("summarize", None))
            ]
            active = await owner.put(HOSTED_SETTING, json=enabled, headers=headers)
            assert active.status_code == 200, active.text
            assert active.json()["selection"] == binding
            assert [row["source"] for row in (await owner.get(BACKGROUND_STATUS)).json()] == [
                "none",
                "hosted",
                "hosted",
            ]
            conversation = await owner.post(
                "/v1/conversations", json={"title": "Hosted summary"}, headers=headers
            )
            assert conversation.status_code == 201
            conversation_id = UUID(conversation.json()["id"])
            clock = SystemClock()
            conversations = PostgresConversationStore(db, PostgresEventLog(db, clock))
            await conversations.post(
                ctx,
                MessageDraft(
                    app.state.conversation_ids(),
                    conversation_id,
                    "user",
                    OWNER,
                    "user",
                    [{"type": "text", "text": "Fixture transcript"}],
                    "Fixture transcript",
                    trust="trusted",
                    provenance=content_origin("user", f"user:{OWNER}"),
                ),
                clock.now(),
            )
            summaries = f"/v1/conversations/{conversation_id}/summaries"
            queued = await owner.post(summaries, headers=headers)
            assert queued.status_code == 202 and queued.json()["queued"]
            async with asyncio.timeout(10):
                while True:
                    page = await owner.get(summaries)
                    assert page.status_code == 200
                    if items := page.json():
                        break
                    await asyncio.sleep(0.05)
            (stored,) = items
            assert stored["content"] == "A stored summary" and stored["trust"] == "untrusted"
            assert (await owner.get(HOSTED_SETTING)).json()["used_or_reserved_microusd"] == 50
            removed = await owner.put(
                catalog_path, json={"json": True, "hosted_fallback": None}, headers=headers
            )
            assert removed.status_code == 204
            assert (await owner.get(HOSTED_SETTING)).json()["candidates"] == []
            with pytest.raises(LocalModelUnavailable):
                _ = [piece async for piece in caller.stream(ctx, summary)]
            revoked = await owner.put(
                HOSTED_SETTING, json={"selection": None, "version": 1}, headers=headers
            )
            assert (
                revoked.json()["selection"] is None
                and revoked.json()["used_or_reserved_microusd"] == 50
            )
            assert (await owner.put(catalog_path, json=pricing, headers=headers)).status_code == 204
            assert (
                await owner.put(HOSTED_SETTING, json=enabled, headers=headers)
            ).status_code == 409
            with pytest.raises(LocalModelUnavailable):
                _ = [piece async for piece in caller.stream(ctx, summary)]
            assert len(calls) == 1
        finally:
            app.state.provider_http = None
