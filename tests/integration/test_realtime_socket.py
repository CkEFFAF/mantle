"""Deliver events over /v1/ws with session authentication, scope checks and cursors."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
import uvicorn
from conftest import DatabaseUrls, psycopg_url
from httpx2 import AsyncClient
from pydantic import SecretStr
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus

from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import Summary
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventPosition

ORIGIN = "https://mantle.example.test"
PASSWORD = "synthetic cherry sky and sandy fields"
USERS = {UUID(int=2401): "ws_alice", UUID(int=2402): "ws_bob"}


@pytest.fixture
def users(migrated_database: DatabaseUrls) -> Iterator[None]:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for user, name in USERS.items():
            conn.execute(
                "INSERT INTO auth.users (id, username, email, password_hash, status, created_at) "
                "VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)",
                (user, name, f"{name}@example.test"),
            )
    try:
        yield
    finally:
        owners = list(USERS)
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.summaries WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute("DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.records WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) "
                "AND parent_id IS NOT NULL",
                (owners,),
            )
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM auth.users WHERE id = ANY(%s::uuid[])", (owners,))


class Session:
    def __init__(self, http: AsyncClient, base: str, cookie: str, csrf: str) -> None:
        self.http = http
        self.base = base
        self.cookie = cookie
        self.csrf = csrf

    async def post(
        self, path: str, body: dict[str, Any], *, key: UUID | None = None
    ) -> dict[str, Any]:
        headers = {"Cookie": self.cookie, CSRF_HEADER: self.csrf}
        if key is not None:
            headers["Idempotency-Key"] = str(key)
        reply = await self.http.post(self.base + path, json=body, headers=headers)
        assert reply.status_code in (200, 201), reply.text
        result: dict[str, Any] = reply.json()
        return result

    def socket(self, origin: str = ORIGIN) -> Any:
        url = self.base.replace("http://", "ws://") + "/v1/ws"
        return connect(url, origin=origin, additional_headers={"Cookie": self.cookie}, proxy=None)  # type: ignore[arg-type]


async def _next(ws: ClientConnection, kind: str, *, record_id: str | None = None) -> dict[str, Any]:
    for _ in range(30):
        message: dict[str, Any] = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if kind not in (message.get("type"), message.get("op")):
            continue
        if record_id is None or message["data"]["payload"]["record_id"] == record_id:
            return message
    raise AssertionError(f"no {kind}")


@pytest.fixture
async def server(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> AsyncIterator[tuple[str, Any]]:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=4,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=ORIGIN,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    runner = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    )
    task = asyncio.create_task(runner.serve())
    while not runner.started:
        await asyncio.sleep(0.05)
    port = runner.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", app
    finally:
        runner.should_exit = True
        await asyncio.wait_for(task, 10)


async def _login_users(
    migrated_database: DatabaseUrls, server: tuple[str, Any], http: AsyncClient
) -> tuple[Session, Session]:
    base, app = server
    sessions = []
    for user_id, name in USERS.items():
        digest = await app.state.password_hasher.hash_new(
            PASSWORD, username=name, email=f"{name}@example.test"
        )
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "UPDATE auth.users SET password_hash = %s WHERE id = %s", (digest, user_id)
            )
        reply = await http.post(base + "/v1/auth/login", json={"login": name, "password": PASSWORD})
        assert reply.status_code == 200
        pairs = [value.split(";", 1)[0] for value in reply.headers.get_list("set-cookie")]
        assert any(pair.startswith(SESSION_COOKIE + "=") for pair in pairs)
        sessions.append(Session(http, base, "; ".join(pairs), reply.json()["csrf_token"]))
    return sessions[0], sessions[1]


@pytest.mark.integration
async def test_events_reach_subscribed_sockets(
    migrated_database: DatabaseUrls, server: tuple[str, Any]
) -> None:
    async with AsyncClient(trust_env=False) as http:
        alice, bob = await _login_users(migrated_database, server, http)
        alice_id, bob_id = USERS
        scope = await alice.post(
            "/v1/scopes", {"parent": f"user:{alice_id}", "kind": "project", "slug": "live"}
        )
        project = scope["id"]
        channel = f"scope:{project}"

        with pytest.raises(InvalidStatus):
            async with alice.socket("https://evil.test"):
                pass

        async with alice.socket() as ws:
            await ws.send(json.dumps({"op": "subscribe", "channels": [{"name": channel}]}))
            await _next(ws, "subscribed")
            created = await alice.post(
                "/v1/records", {"scope": project, "type": "note", "body": {"text": "Live note"}}
            )
            # The dispatcher may still be delivering the linked project record.
            event = await _next(ws, "record.created", record_id=created["id"])
            assert event["ch"] == channel
            assert event["data"]["payload"]["record_id"] == created["id"]
            first_seq = event["seq"]
            await alice.post(
                "/v1/records", {"scope": project, "type": "note", "body": {"text": "Second"}}
            )
            second = await _next(ws, "record.created")
            assert EventPosition.decode(second["seq"]) > EventPosition.decode(first_seq)
            await ws.send(json.dumps({"op": "ping"}))
            await _next(ws, "pong")

        async with alice.socket() as ws:
            subscribe = {"op": "subscribe", "channels": [{"name": channel, "cursor": first_seq}]}
            await ws.send(json.dumps(subscribe))
            await _next(ws, "subscribed")
            replayed = await _next(ws, "record.created")
            assert replayed["seq"] == second["seq"]

        async with bob.socket() as ws:
            await ws.send(json.dumps({"op": "subscribe", "channels": [{"name": channel}]}))
            refused = await _next(ws, "error")
            assert refused == {"op": "error", "code": "not_found", "ch": channel}
            await ws.send(json.dumps({"op": "subscribe", "channels": [{"name": "user"}]}))
            await _next(ws, "subscribed")
            await alice.post(
                "/v1/records", {"scope": project, "type": "note", "body": {"text": "Private"}}
            )
            owned_project = await bob.post(
                "/v1/scopes", {"parent": f"user:{bob_id}", "kind": "project", "slug": "own"}
            )
            # Creating Bob's project emits its linked record first. Alice's note must
            # not appear before either of Bob's events.
            for event_type in ("record.created", "scope.created"):
                mine = json.loads(await asyncio.wait_for(ws.recv(), 10))
                assert mine["type"] == event_type
                assert mine["data"]["owner_id"] == str(bob_id)
                assert mine["data"]["scope_id"] == owned_project["id"]


@pytest.mark.integration
async def test_conversation_subscription_is_private_and_replayable(
    migrated_database: DatabaseUrls, server: tuple[str, Any]
) -> None:
    async with AsyncClient(trust_env=False) as http:
        alice, bob = await _login_users(migrated_database, server, http)
        target = await alice.post("/v1/conversations", {"title": "Updates"})
        other = await alice.post("/v1/conversations", {"title": "Separate chat"})
        channel = f"conversation:{target['id']}"
        subscribe = {"op": "subscribe", "channels": [{"name": channel}]}
        async with bob.socket() as ws:
            await ws.send(json.dumps(subscribe))
            assert await _next(ws, "error") == {"op": "error", "code": "not_found", "ch": channel}

        async with alice.socket() as ws:
            await ws.send(json.dumps(subscribe))
            subscribed = await _next(ws, "subscribed")
            body = {"content": [{"type": "text", "text": "Chat update"}]}
            await alice.post(f"/v1/conversations/{other['id']}/messages", body, key=UUID(int=2491))
            message = await alice.post(
                f"/v1/conversations/{target['id']}/messages", body, key=UUID(int=2492)
            )
            delivered = await _next(ws, "message.created")
            assert delivered["ch"] == channel
            assert delivered["data"]["payload"]["message_id"] == message["id"]
            _, app = server
            database = await app.state.databases.get()
            clock = SystemClock()
            store = PostgresConversationStore(database, PostgresEventLog(database, clock))
            ctx = TenantContext(next(iter(USERS)))
            conversation_id = UUID(target["id"])
            plan = await store.summary_target(ctx, conversation_id)
            assert plan is not None
            stored = await store.save_summary(
                ctx,
                plan,
                Summary(
                    UUID(int=2493),
                    conversation_id,
                    plan.through_id,
                    "Latest updates",
                    "scripted",
                    "manual",
                    clock.now(),
                ),
            )
            assert stored
            summary = await _next(ws, "summary.created")
            assert summary["ch"] == channel
            assert summary["data"]["payload"]["summary_id"] == str(UUID(int=2493))
            assert "content" not in summary["data"]["payload"]
        async with alice.socket() as ws:
            subscribe["channels"][0]["cursor"] = subscribed["seq"]
            await ws.send(json.dumps(subscribe))
            replay = await _next(ws, "message.created")
            assert replay["seq"] == delivered["seq"]


@pytest.mark.integration
async def test_streams_before_completion_and_replays_after_reconnect(
    migrated_database: DatabaseUrls, server: tuple[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    continue_stream = asyncio.Event()
    provider_stopped = asyncio.Event()

    async def model(self: RouterCaller, ctx: Any, call: ModelCall) -> AsyncIterator[ModelPiece]:
        if call.profile == "classify":
            text = '{"decision":"steer","confidence":0.2}'
        elif call.messages[-1].content == "Investigate the traces":
            yield ModelPiece("token", "开始")
            await continue_stream.wait()
            yield ModelPiece("token", "完成")
            text = "开始完成"
        elif call.messages[-1].content == "Cancel this stream":
            try:
                yield ModelPiece("token", "Partial")
                await asyncio.Event().wait()
            finally:
                provider_stopped.set()
            return
        else:
            text = "Handled separately"
        yield ModelPiece("done", reply=ModelReply(text, (), "scripted"))

    monkeypatch.setattr(RouterCaller, "stream", model)
    async with AsyncClient(trust_env=False) as http, asyncio.timeout(35):
        alice, bob = await _login_users(migrated_database, server, http)
        bot = await alice.post(
            "/v1/bots",
            {"template": "general", "name": "Reviewer", "slug": "reviewer"},
            key=UUID(int=2550),
        )
        chat = await alice.post("/v1/conversations", {"bot_ids": [bot["id"]]})
        channel = f"conversation:{chat['id']}"
        bot_channel = f"tasks:{bot['id']}"
        path = f"/v1/conversations/{chat['id']}/messages"
        subscribe = {"op": "subscribe", "channels": [{"name": channel}, {"name": bot_channel}]}
        alice_headers = {"Cookie": alice.cookie, CSRF_HEADER: alice.csrf}

        async def messages() -> list[dict[str, Any]]:
            response = await http.get(alice.base + path, headers=alice_headers)
            assert response.status_code == 200
            result: list[dict[str, Any]] = response.json()
            return result

        async with alice.socket() as ws:
            await ws.send(json.dumps(subscribe))
            await _next(ws, "subscribed")
            await _next(ws, "subscribed")
            await alice.post(
                path,
                {"content": [{"type": "text", "text": "Investigate the traces"}]},
                key=UUID(int=2551),
            )
            progress = await _next(ws, "run.progress")
            assert progress["ch"] == bot_channel
            delta = await _next(ws, "message.delta")
            partial_id = delta["data"]["payload"]["message_id"]
            assert delta["data"]["delta"] == "开始"
            assert (delta["data"]["payload"]["start"], delta["data"]["payload"]["end"]) == (0, 2)
            partial = next(msg for msg in await messages() if msg["id"] == partial_id)
            assert partial["status"] == "streaming"

            await alice.post(
                path,
                {"content": [{"type": "text", "text": "What about that?"}]},
                key=UUID(int=2552),
            )
            while not (
                options := [
                    msg for msg in await messages() if msg["content"][0]["type"] == "choice"
                ]
            ):
                await asyncio.sleep(0.02)
            (choice,) = options
            choice_url = alice.base + f"/v1/messages/{choice['id']}/choose"
            selection = {"option_id": "new"}
            guest = await http.post(choice_url, json=selection)
            stranger = await http.post(
                choice_url, json=selection, headers={"Cookie": bob.cookie, CSRF_HEADER: bob.csrf}
            )
            no_csrf = await http.post(choice_url, json=selection, headers={"Cookie": alice.cookie})
            malformed = await http.post(choice_url, json={"option_id": " "}, headers=alice_headers)
            assert (
                guest.status_code,
                stranger.status_code,
                no_csrf.status_code,
                malformed.status_code,
            ) == (401, 404, 403, 422)
            chosen = await asyncio.gather(
                *[http.post(choice_url, json=selection, headers=alice_headers) for _ in range(2)]
            )
            assert [response.status_code for response in chosen] == [202, 202]
            earlier_option = choice["content"][0]["options"][0]["id"]
            conflicting = await http.post(
                choice_url, json={"option_id": earlier_option}, headers=alice_headers
            )
            assert conflicting.status_code == 409
        continue_stream.set()
        while True:
            visible = await messages()
            partial = next(msg for msg in visible if msg["id"] == partial_id)
            if partial["status"] == "complete" and any(
                msg["content"][0].get("text") == "Handled separately" for msg in visible
            ):
                break
            await asyncio.sleep(0.02)
        assert partial["content"][0]["text"] == "开始完成"
        answered = next(msg for msg in visible if msg["id"] == choice["id"])
        assert answered["content"][0]["answered"] == "new"

        async with alice.socket() as ws:
            await ws.send(
                json.dumps(
                    {"op": "subscribe", "channels": [{"name": channel, "cursor": delta["seq"]}]}
                )
            )
            replayed = await _next(ws, "message.delta")
            assert replayed["data"]["delta"] == "完成"
            assert replayed["data"]["payload"]["start"] == 2
            completed = await _next(ws, "message.completed")
            assert completed["data"]["payload"]["message_id"] == partial_id
            listed = await http.get(alice.base + "/v1/tasks", headers=alice_headers)
            assert len(listed.json()) == 2
            while any(task["status"] != "done" for task in listed.json()):
                await asyncio.sleep(0.02)
                listed = await http.get(alice.base + "/v1/tasks", headers=alice_headers)
            await alice.post(
                path,
                {"content": [{"type": "text", "text": "Cancel this stream"}]},
                key=UUID(int=2553),
            )
            allowed_delta = await _next(ws, "message.delta")
            failed_id = allowed_delta["data"]["payload"]["message_id"]
            streaming = next(msg for msg in await messages() if msg["id"] == failed_id)
            task_id = streaming["task_id"]
            cancelled = await http.post(
                alice.base + f"/v1/tasks/{task_id}/cancel", headers=alice_headers
            )
            assert cancelled.status_code == 200
            await asyncio.wait_for(provider_stopped.wait(), 5)
            failed = next(msg for msg in await messages() if msg["id"] == failed_id)
            assert failed["status"] == "failed"

    # The event log stores offsets. Only the authorized conversation stream may read text.
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        rows = conn.execute(
            "SELECT payload FROM public.events WHERE type = 'message.delta' AND owner_id = %s",
            (next(iter(USERS)),),
        ).fetchall()
    assert rows
    assert all("text" not in payload and "delta" not in payload for (payload,) in rows)
