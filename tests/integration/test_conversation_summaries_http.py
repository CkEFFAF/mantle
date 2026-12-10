"""Generate manual and idle summaries through the real gateway and queue."""

import asyncio
import json
from collections.abc import AsyncIterator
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

from mantle.auth.sessions import CSRF_HEADER
from mantle.convo.summaries import IDLE_FOR
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply, ModelUnavailable
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore, PostgresSummaryDiscovery
from mantle.substrate.conversations_protocol import MessageDraft, text_blocks
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog


@pytest.mark.integration
async def test_summary_requests_retry_and_idle_work_continues_in_batches(
    migrated_database: DatabaseUrls,
    group_db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin = "https://mantle.example.test"
    clock = FakeClock(SystemClock().now())
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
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
    app.state.conversation_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.149", 12345))
    calls: list[dict[str, Any]] = []
    first_attempt = asyncio.Event()
    allow_first = asyncio.Event()
    stale_started = asyncio.Event()
    allow_stale = asyncio.Event()
    ctx = TenantContext(OWNER)
    events = PostgresEventLog(group_db, clock)
    store = PostgresConversationStore(group_db, events)

    async def stream(
        self: RouterCaller, tenant: TenantContext, call: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        assert tenant == ctx and not call.tools and call.profile == "summarize"
        transcript = json.loads(call.messages[-1].content)
        calls.append(transcript)
        if len(calls) == 1:
            first_attempt.set()
            await allow_first.wait()
            raise ModelUnavailable
        if any(turn["text"] == "Obsolete decision" for turn in transcript["messages"]):
            stale_started.set()
            await allow_stale.wait()
        yield ModelPiece("done", reply=ModelReply(f"Decision summary {len(calls)}", (), "scripted"))

    monkeypatch.setattr(RouterCaller, "stream", stream)
    password = "synthetic spice and winter exercise cabinet"
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
            asyncio.timeout(40),
        ):
            auth = PostgresAuthStore(group_db)

            async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    password, username=user.username, email=user.email
                )
                await auth.update_user(user_id, {"password_hash": digest})
                logged = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": password}
                )
                assert logged.status_code == 200
                return {CSRF_HEADER: logged.json()["csrf_token"]}

            headers = await login(owner, OWNER)
            other_headers = await login(stranger, STRANGER)
            created = await owner.post(
                "/v1/conversations", json={"title": "Planning"}, headers=headers
            )
            assert created.status_code == 201
            conversation_id = UUID(created.json()["id"])
            path = f"/v1/conversations/{conversation_id}"
            summary_path = f"{path}/summaries"
            empty = await owner.post(summary_path, headers=headers)
            assert empty.status_code == 202 and not empty.json()["queued"]
            no_csrf = await owner.post(summary_path)
            foreign_post = await stranger.post(summary_path, headers=other_headers)
            foreign_read = await stranger.get(summary_path)
            assert (no_csrf.status_code, foreign_post.status_code, foreign_read.status_code) == (
                403,
                404,
                404,
            )

            sent = await owner.post(
                f"{path}/messages",
                json={"content": text_blocks("Wednesday is the release date")},
                headers={**headers, "Idempotency-Key": str(UUID(int=3731))},
            )
            assert sent.status_code == 201
            first_id = sent.json()["id"]
            queued = await owner.post(summary_path, headers=headers)
            assert queued.status_code == 202
            assert queued.json() == {"queued": True, "upto_message_id": first_id}
            await first_attempt.wait()
            repeated = await owner.post(summary_path, headers=headers)
            assert repeated.json() == queued.json()
            current = await owner.get(summary_path)
            assert current.status_code == 200 and current.json() == []
            allow_first.set()

            # The queue uses this clock for its retry schedule, so no real 30 minute wait is needed.
            while True:
                clock.advance(timedelta(seconds=2))
                response = await owner.get(summary_path)
                if response.json():
                    break
                await asyncio.sleep(0.08)
            (manual,) = response.json()
            assert (manual["kind"], manual["upto_message_id"]) == ("manual", first_id)
            assert len(calls) == 2 and calls[0] == calls[1]
            no_work = await owner.post(summary_path, headers=headers)
            assert no_work.status_code == 202 and not no_work.json()["queued"]

            for index in range(33):
                text = f"Review item {index + 1}"
                message = await store.post(
                    ctx,
                    MessageDraft(
                        app.state.conversation_ids(),
                        conversation_id,
                        "user",
                        OWNER,
                        "user",
                        text_blocks(text),
                        text,
                    ),
                    clock.now(),
                )
            clock.advance(timedelta(minutes=29))
            too_early = await PostgresSummaryDiscovery(group_db).due(clock.now() - IDLE_FOR)
            assert all(target.conversation_id != conversation_id for _, target in too_early)
            clock.advance(timedelta(minutes=1, seconds=30))

            while True:
                current = await owner.get(summary_path)
                summaries = current.json()
                if summaries[0]["upto_message_id"] == str(message.id):
                    break
                await asyncio.sleep(0.08)
            assert [row["kind"] for row in summaries] == ["idle", "idle", "manual"]
            assert len(calls[2]["messages"]) == 32 and len(calls[3]["messages"]) == 1
            assert calls[2]["previous"] == manual["content"]
            assert calls[3]["previous"] == summaries[1]["content"]
            happened = await events.list(ctx, types={"summary.created"})
            assert len(happened) == 3 and all("content" not in event.payload for event in happened)

            obsolete = await owner.post(
                f"{path}/messages",
                json={"content": text_blocks("Obsolete decision")},
                headers={**headers, "Idempotency-Key": str(UUID(int=3732))},
            )
            assert obsolete.status_code == 201
            obsolete_id = obsolete.json()["id"]
            request = await owner.post(summary_path, headers=headers)
            assert request.json() == {"queued": True, "upto_message_id": obsolete_id}
            await stale_started.wait()
            edited = await owner.patch(
                f"/v1/messages/{obsolete_id}",
                json={"content": text_blocks("Updated decision")},
                headers=headers,
            )
            assert edited.status_code == 200
            allow_stale.set()
            while True:
                current = await owner.get(summary_path)
                valid_rows = current.json()
                if valid_rows[0]["upto_message_id"] == obsolete_id:
                    break
                await asyncio.sleep(0.08)
            assert calls[-1]["messages"] == [{"role": "user", "text": "Updated decision"}]
            assert len(valid_rows) == 4 and valid_rows[0]["content"] == "Decision summary 6"

            redacted = await owner.delete(f"/v1/messages/{first_id}", headers=headers)
            assert redacted.status_code == 204
            after_redaction = await owner.get(summary_path)
            assert after_redaction.json() == []

            archived = await owner.patch(
                path, json={"version": created.json()["version"], "archived": True}, headers=headers
            )
            assert archived.status_code == 200
            archived_request = await owner.post(summary_path, headers=headers)
            assert archived_request.status_code == 409
            reopened = await owner.patch(
                path,
                json={"version": archived.json()["version"], "archived": False},
                headers=headers,
            )
            assert reopened.status_code == 200
            queued_again = await owner.post(summary_path, headers=headers)
            assert queued_again.status_code == 202 and queued_again.json()["queued"]
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.summaries WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, ([OWNER, STRANGER],))
