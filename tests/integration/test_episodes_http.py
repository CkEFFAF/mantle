"""Read episodes from the real gateway after idle discovery and model processing."""

import asyncio
import json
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
from mantle.core.trust import origin
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.memory.episodes import IDLE_FOR
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MessageDraft, text_blocks
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

PASSWORD = "synthetic memory route spring and river"
OLD_PREFERENCE = "I prefer my report in English."
NEW_PREFERENCE = "I prefer my report in Chinese."


@pytest.mark.integration
async def test_episode_api_from_idle_queue_with_session_and_pat(
    migrated_database: DatabaseUrls,
    tmp_path: Path,
    group_db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FakeClock(SystemClock().now())
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    address = "https://mantle.example.test"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=3,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3"}),
            public_url=address,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.conversation_clock = clock
    app.state.memory_clock = clock
    ctx = TenantContext(OWNER)
    store = PostgresConversationStore(group_db, PostgresEventLog(group_db, clock))
    prompts: list[ModelCall] = []

    async def stream(
        _self: RouterCaller, tenant: TenantContext, call: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        assert tenant == ctx and call.background and not call.tools
        if call.profile == "distill":
            payload = json.loads(call.messages[-1].content)
            (old,) = payload["existing"]
            (message,) = payload["messages"]
            assert old["text"] == OLD_PREFERENCE
            output = json.dumps(
                {
                    "operations": [
                        {
                            "action": "supersede",
                            "kind": "preference",
                            "scope": "personal",
                            "target_id": old["id"],
                            "text": NEW_PREFERENCE,
                            "evidence_ids": [message["id"]],
                            "confidence": 1.0,
                        }
                    ]
                }
            )
        elif call.response_format == "json_object":
            assert call.profile == "summarize"
            prompts.append(call)
            turns = json.loads(call.messages[-1].content)
            if len(turns) == 1:
                yield ModelPiece(
                    "done",
                    reply=ModelReply(
                        '{"episodes":[{"first":1,"last":1,"title":"Report","summary":"report"}]}',
                        (),
                        "fixture-model",
                    ),
                )
                return
            assert [turn["number"] for turn in turns] == [1, 2]
            output = json.dumps(
                {
                    "episodes": [
                        {
                            "first": 1,
                            "last": 1,
                            "title": "Embedding",
                            "summary": "Compare embedding accuracy",
                        },
                        {"first": 2, "last": 2, "title": "Usage", "summary": "Check model usage"},
                    ]
                }
            )
        else:
            output = "A conversation summary for the existing M2 view"
        yield ModelPiece("done", reply=ModelReply(output, (), "fixture-model"))

    monkeypatch.setattr(RouterCaller, "stream", stream)
    transport = ASGITransport(app=app, client=("192.0.2.234", 12345))
    auth = PostgresAuthStore(group_db)

    async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
        user = await auth.user_by_id(user_id)
        assert user is not None
        digest = await app.state.password_hasher.hash_new(
            PASSWORD, username=user.username, email=user.email
        )
        await auth.update_user(user.id, {"password_hash": digest})
        logged = await client.post(
            "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
        )
        assert logged.status_code == 200
        stepped = await client.post(
            "/v1/auth/step-up",
            json={"password": PASSWORD},
            headers={CSRF_HEADER: logged.json()["csrf_token"]},
        )
        assert stepped.status_code == 204
        return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=address, transport=transport) as owner,
            AsyncClient(base_url=address, transport=transport) as stranger,
            asyncio.timeout(30),
        ):
            assert (await owner.get("/v1/episodes")).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER)
            created = await owner.post(
                "/v1/conversations", json={"title": "Memory test"}, headers=headers
            )
            assert created.status_code == 201
            conversation_id = UUID(created.json()["id"])
            for content in ("Compare embedding accuracy", "Check model usage"):
                clock.advance(timedelta(seconds=1))
                await store.post(
                    ctx,
                    MessageDraft(
                        app.state.conversation_ids(),
                        conversation_id,
                        "user",
                        OWNER,
                        "user",
                        text_blocks(content),
                        content,
                        trust="trusted",
                        provenance=origin("user", f"user:{OWNER}"),
                    ),
                    clock.now(),
                )
            assert (await owner.get("/v1/episodes")).json()["items"] == []
            clock.advance(IDLE_FOR + timedelta(seconds=1))
            episodes_path = "/v1/episodes"
            summary_path = f"/v1/conversations/{conversation_id}/summaries"
            async with asyncio.timeout(12):
                while True:
                    episodes = (await owner.get(episodes_path, params={"limit": 1})).json()
                    if episodes["items"] and (await owner.get(summary_path)).json():
                        break
                    await asyncio.sleep(0.05)
            (most_recent,) = episodes["items"]
            assert most_recent["title"] == "Usage" and episodes["next_cursor"]
            next_page = await owner.get(
                episodes_path, params={"cursor": episodes["next_cursor"], "limit": 1}
            )
            (earliest,) = next_page.json()["items"]
            assert earliest["title"] == "Embedding" and next_page.json()["next_cursor"] is None
            assert len(prompts) == 1
            target = f"{episodes_path}/{earliest['id']}"
            detail = await owner.get(target)
            assert detail.status_code == 200 and detail.headers["cache-control"] == "no-store"
            assert [r["text"] for r in detail.json()["messages"]] == ["Compare embedding accuracy"]
            assert (await stranger.get(target)).status_code == 404
            assert (await stranger.get(episodes_path)).json()["items"] == []
            assert (await owner.get(episodes_path, params={"cursor": "invalid"})).status_code == 422

            async def token(operation: str) -> dict[str, str]:
                issued = await owner.post(
                    "/v1/tokens",
                    headers=headers,
                    json={
                        "name": f"Episode {operation}",
                        "expires_at": (SystemClock().now() + timedelta(hours=2)).isoformat(),
                        "grants": [{"scope_pattern": f"user:{OWNER}", "ops": [operation]}],
                    },
                )
                assert issued.status_code == 201, issued.text
                return {"Authorization": "Bearer " + issued.json()["token"]}

            recall_token = await token("memory.recall")
            conversation_token = await token("conversations.read")
            assert (await owner.get(target, headers=recall_token)).status_code == 200
            missing = await owner.get(episodes_path, headers=conversation_token)
            assert missing.status_code == 403

            initial = await owner.post(
                "/v1/memory",
                json={"scope": f"user:{OWNER}", "kind": "preference", "content": OLD_PREFERENCE},
                headers={**headers, "Idempotency-Key": str(UUID(int=95950))},
            )
            assert initial.status_code == 201, initial.text
            memory_path = f"/v1/memory/{initial.json()['id']}"
            assert (await owner.get(memory_path, headers=recall_token)).json()["lineage"] == []
            assert (
                await owner.post("/v1/memory/browse", json={}, headers=recall_token)
            ).status_code == 401
            stale = await owner.post(
                f"{memory_path}/feedback", json={"signal": "wrong", "version": 100}, headers=headers
            )
            assert stale.status_code == 409
            stale_delete = await owner.delete(memory_path, headers=headers, params={"version": 100})
            assert stale_delete.status_code == 409
            assert (await owner.get(memory_path)).json()["lineage"][0]["operation"] == "add"
            assert (await owner.get(memory_path, headers=conversation_token)).status_code == 403
            helpful = await owner.post(
                f"{memory_path}/feedback", json={"signal": "useful", "version": 1}, headers=headers
            )
            assert helpful.status_code == 200 and helpful.json()["feedback"] == 1
            last_feedback = (await owner.get(memory_path)).json()["lineage"][0]
            assert last_feedback["operation"] == "reinforce"
            undo_feedback = await owner.post(
                f"/v1/memory/lineage/{last_feedback['id']}/undo", headers=headers
            )
            assert undo_feedback.status_code == 204
            assert (await owner.get(memory_path)).json()["feedback"] == 0
            second = await owner.post(
                "/v1/conversations", json={"title": "Preference"}, headers=headers
            )
            assert second.status_code == 201
            preference_chat = UUID(second.json()["id"])
            clock.advance(timedelta(seconds=1))
            reminder = f"Remember that {NEW_PREFERENCE}"
            await store.post(
                ctx,
                MessageDraft(
                    app.state.conversation_ids(),
                    preference_chat,
                    "user",
                    OWNER,
                    "user",
                    text_blocks(reminder),
                    reminder,
                    trust="trusted",
                    provenance=origin("user", f"user:{OWNER}"),
                ),
                clock.now(),
            )
            clock.advance(IDLE_FOR + timedelta(seconds=1))
            questions_path = "/v1/memory/questions"
            assert (await owner.get(questions_path, headers=conversation_token)).status_code == 401
            assert (await stranger.get(questions_path)).json() == []
            async with asyncio.timeout(10):
                while not (pending := (await owner.get(questions_path)).json()):
                    await asyncio.sleep(0.05)
            (question,) = pending
            assert (question["existing_text"], question["proposed_text"]) == (
                OLD_PREFERENCE,
                NEW_PREFERENCE,
            )
            message_id = question["message_id"]
            listed = await owner.get(
                f"/v1/conversations/{preference_chat}/messages", headers=conversation_token
            )
            assert listed.status_code == 200
            (card,) = (entry for entry in listed.json() if entry["id"] == message_id)
            assert OLD_PREFERENCE not in str(card) and NEW_PREFERENCE not in str(card)
            chat_messages = f"/v1/conversations/{preference_chat}/messages"
            browser_reply = await owner.get(chat_messages)
            (browser_card,) = (entry for entry in browser_reply.json() if entry["id"] == message_id)
            assert browser_card["content"][0]["memory_question"] == "open"
            assert browser_card["content"][0]["existing_text"] == OLD_PREFERENCE
            assert browser_card["content"][0]["proposed_text"] == NEW_PREFERENCE
            decision = {"answer": "use_new"}
            question_path = f"{questions_path}/{question['id']}"
            assert (
                await stranger.post(question_path, json=decision, headers=stranger_headers)
            ).status_code == 404
            assert (
                await owner.post(question_path, json={"answer": "invalid"}, headers=headers)
            ).status_code == 422
            message_path = f"/v1/messages/{message_id}"
            redacted = await owner.delete(message_path, headers=headers)
            assert redacted.status_code == 204
            withdrawn = await owner.post(
                f"{message_path}/choose", json={"option_id": "use_new"}, headers=headers
            )
            assert withdrawn.status_code == 409
            accepted = await owner.post(question_path, json=decision, headers=headers)
            assert accepted.status_code == 204
            assert (await owner.get(memory_path)).json()["status"] == "superseded"

            forgotten = await owner.delete(memory_path, headers=headers)
            assert forgotten.status_code == 200 and forgotten.json()["status"] == "deleted"
            assert (await owner.get(memory_path)).status_code == 404
            restore_params = {"include_deleted": True}
            assert (
                await owner.get(memory_path, params=restore_params, headers=recall_token)
            ).status_code == 404
            tombstone = await owner.get(memory_path, params=restore_params)
            last = tombstone.json()["lineage"][0]
            assert last["operation"] == "forget"
            undo = await owner.post(f"/v1/memory/lineage/{last['id']}/undo", headers=headers)
            assert undo.status_code == 204
            assert (await owner.get(memory_path)).json()["status"] == "superseded"
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
            for query in (
                "DELETE FROM admin.jobs WHERE owner_id = %s",
                "DELETE FROM public.memory_items WHERE owner_id = %s",
                "DELETE FROM public.episodes WHERE owner_id = %s",
                "DELETE FROM public.summaries WHERE owner_id = %s",
                "DELETE FROM public.messages WHERE owner_id = %s",
                "DELETE FROM public.conversations WHERE owner_id = %s",
            ):
                connection.execute(query, (OWNER,))
