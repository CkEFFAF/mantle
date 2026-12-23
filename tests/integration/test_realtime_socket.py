"""Deliver events over /v1/ws with session authentication, scope checks and cursors."""

import asyncio
import json
from base64 import b64decode, b64encode
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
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
from websockets.exceptions import ConnectionClosed, InvalidStatus

from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import CallRef, ModelCall, ModelPiece, ModelReply
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import Summary
from mantle.substrate.devices_protocol import device_event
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
            conn.execute(
                "DELETE FROM public.upload_sessions WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute(
                "DELETE FROM public.library_items WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute("DELETE FROM public.blobs WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.idempotency_keys WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute("DELETE FROM public.summaries WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.steering_messages WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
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
    async with _gateway(migrated_database, tmp_path) as running:
        yield running


@asynccontextmanager
async def _gateway(
    migrated_database: DatabaseUrls,
    tmp_path: Path,
    *,
    documents: bool = False,
    office: bool = False,
    automation: bool = False,
    transfers: bool = False,
    pool_size: int = 4,
) -> AsyncIterator[tuple[str, Any]]:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=pool_size,
            secrets_dir=secrets,
            features=frozenset(
                {"m1", "m2"}
                | ({"m4"} if documents else set())
                | ({"m5"} if automation else set())
                | ({"m6"} if transfers else set())
            ),
            storage_path=tmp_path / "objects",
            public_url=ORIGIN,
            office_url="https://office.example.test" if office else None,
            office_preview_enabled=office,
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
async def test_device_changes_reach_only_their_owner(
    migrated_database: DatabaseUrls, server: tuple[str, Any]
) -> None:
    async with AsyncClient(trust_env=False) as http:
        alice, bob = await _login_users(migrated_database, server, http)
        alice_id, bob_id = USERS
        database = await server[1].state.databases.get()
        log = PostgresEventLog(database, SystemClock())
        subscribe = json.dumps({"op": "subscribe", "channels": [{"name": "devices"}]})
        async with alice.socket() as mine, bob.socket() as theirs:
            for ws in (mine, theirs):
                await ws.send(subscribe)
                await _next(ws, "subscribed")
            for owner, device in ((alice_id, UUID(int=2501)), (bob_id, UUID(int=2502))):
                await log.append(TenantContext(owner), device_event(owner, "device.online", device))
            for ws, device in ((mine, UUID(int=2501)), (theirs, UUID(int=2502))):
                hint = json.loads(await asyncio.wait_for(ws.recv(), 10))
                assert hint["type"] == "device.online"
                assert hint["data"] == {"device_id": str(device)}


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
        other = await alice.post(
            "/v1/bots",
            {"template": "general", "name": "Writer", "slug": "writer"},
            key=UUID(int=2549),
        )
        # With several bots a model still decides what a message is about.
        both = {"kind": "group", "title": "Team", "bot_ids": [bot["id"], other["id"]]}
        chat = await alice.post("/v1/conversations", both)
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


@pytest.mark.integration
async def test_document_http_and_collaboration(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
    from pycrdt import (
        Doc,
        Text,
        create_awareness_message,
        create_sync_message,
        create_update_message,
        handle_sync_message,
        write_message,
    )

    root = f"user:{next(iter(USERS))}"
    path = "/v1/documents"
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, _ = server
        for verb, url in (
            ("GET", path + "?scope_id=" + root),
            ("POST", path),
            ("GET", path + "/" + str(UUID(int=4))),
            ("POST", path + "/" + str(UUID(int=4)) + "/snapshot"),
            ("PUT", path + "/" + str(UUID(int=4)) + "/text"),
        ):
            assert (await http.request(verb, base + url)).status_code == 401
        alice, bob = await _login_users(migrated_database, server, http)
        headers = {"Cookie": alice.cookie}
        other = {"Cookie": bob.cookie, CSRF_HEADER: bob.csrf}
        body = {"scope_id": root, "format": "markdown", "name": "Draft"}
        assert (await http.post(base + path, json=body, headers=headers)).status_code == 403
        assert (await http.post(base + path, json=body, headers=other)).status_code == 404
        assert (
            await http.post(
                base + path,
                json={**body, "format": "invalid"},
                headers={**headers, CSRF_HEADER: alice.csrf},
            )
        ).status_code == 422
        doc = await alice.post(path, body, key=UUID(int=501))
        assert doc == await alice.post(path, body, key=UUID(int=501))
        assert doc["name"] == "Draft.md" and doc["seq"] == 0
        key = doc["id"]
        url = path + "/" + key
        assert (await http.get(base + path + "?scope_id=" + root, headers=headers)).json()["items"][
            0
        ]["id"] == key
        assert (await http.get(base + url, headers=headers)).json() == doc
        assert (await http.get(base + path + "?scope_id=" + root, headers=other)).status_code == 404
        assert (
            await http.get(base + path + "?scope_id=" + root + "&limit=0", headers=headers)
        ).status_code == 422
        assert (await http.get(base + url, headers=other)).status_code == 404
        assert (await http.post(base + url + "/snapshot", headers=other)).status_code == 404
        assert (await http.post(base + url + "/snapshot", headers=headers)).status_code == 403
        channel = "document:" + key
        subscribe = json.dumps({"op": "subscribe", "channels": [{"name": channel}]})

        def command(data: bytes) -> str:
            return json.dumps(
                {"op": "document", "ch": channel, "request": 2, "data": b64encode(data).decode()}
            )

        async with alice.socket() as left, alice.socket() as right, bob.socket() as foreign:
            await foreign.send(subscribe)
            assert (await _next(foreign, "error"))["code"] == "not_found"
            await foreign.send(command(create_update_message(b"\0\0")))
            assert (await _next(foreign, "error"))["code"] == "not_found"
            for socket in (left, right):
                await socket.send(subscribe)
                assert (await _next(socket, "subscribed"))["ch"] == channel
                first = await _next(socket, "document.sync")
                assert b64decode(first["data"]) == create_sync_message(Doc())
            await left.send(command(b"\x00\x02\x04\x00\x00"))
            assert (await _next(left, "error"))["code"] == "validation_failed"
            presence = create_awareness_message(b"\x01\x01\x01" + write_message(b'{"active":true}'))
            await left.send(command(presence))
            assert b64decode((await _next(right, "document.sync"))["data"]) == presence
            first_doc = Doc({"body": Text("中文")})
            second_doc = Doc({"body": Text("offline")})
            await left.send(command(create_update_message(first_doc.get_update())))
            assert (await _next(left, "document.ack"))["seq"] == 1
            await right.send(command(create_update_message(second_doc.get_update())))
            handle_sync_message(
                b64decode((await _next(right, "document.sync"))["data"])[1:], second_doc
            )
            assert (await _next(right, "document.ack"))["seq"] == 2
            handle_sync_message(
                b64decode((await _next(left, "document.sync"))["data"])[1:], first_doc
            )
            assert str(first_doc["body"]) == str(second_doc["body"])
            snap = await alice.post(url + "/snapshot", {}, key=UUID(int=502))
            assert snap["snapshot_seq"] == 2
            assert (await alice.post(url + "/snapshot", {})) == snap
            content_url = base + "/v1/library/" + key + "/content"
            assert (await http.get(content_url, headers=headers)).text == str(first_doc["body"])
            state = first_doc.get_state()
            first_doc["body"].insert(0, "saved-")
            await left.send(command(create_update_message(first_doc.get_update(state))))
            assert (await _next(left, "document.ack"))["seq"] == 3
        async with asyncio.timeout(5):
            while (await http.get(base + url, headers=headers)).json()["snapshot_seq"] != 3:
                await asyncio.sleep(0.05)
        note = await alice.post(path, {**body, "name": "Note", "text": "# 甲\r\n\r\n乙"})
        words = path + "/" + note["id"] + "/text"
        writer = {**headers, CSRF_HEADER: alice.csrf}

        async def put(headers: dict[str, str], seq: int, text: str) -> int:
            sent = {"seq": seq, "text": text}
            return (await http.put(base + words, json=sent, headers=headers)).status_code

        assert await put(headers, 0, "x") == 403 and await put(other, 0, "x") == 404
        assert await put(writer, -1, "x") == 422 and await put(writer, 0, "x" * 200_001) == 422
        assert await put(writer, 0, "# 甲\n\n丙") == 200 and await put(writer, 0, "x") == 409
        shown = await http.get(base + "/v1/library/" + note["id"] + "/content", headers=headers)
        assert shown.text == "# 甲\n\n丙"
    # Restart the actual gateway, retaining only persisted storage and the session cookie.
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as restarted,
    ):
        base, _ = restarted
        alice = Session(http, base, alice.cookie, alice.csrf)
        async with alice.socket() as again:
            await again.send(subscribe)
            await _next(again, "document.sync")
            recovered = Doc({"body": Text()})
            await again.send(command(create_sync_message(recovered)))
            handle_sync_message(
                b64decode((await _next(again, "document.sync"))["data"])[1:], recovered
            )
            assert str(recovered["body"]) == str(first_doc["body"])
            meta = await http.get(base + "/v1/library/" + key, headers=headers)
            deleted = await http.delete(
                base + "/v1/library/" + key + "?version=" + str(meta.json()["version"]),
                headers={**headers, CSRF_HEADER: alice.csrf},
            )
            assert deleted.status_code == 204
            await again.send(command(create_sync_message(recovered)))
            assert (await _next(again, "revoked"))["ch"] == channel
        assert (await http.get(base + url, headers=headers)).status_code == 404


@pytest.mark.integration
async def test_library_grant_can_download_but_not_open_live_document(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
    root = f"user:{next(iter(USERS))}"
    path = "/v1/documents"
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, _ = server
        owner, _ = await _login_users(migrated_database, server, http)
        body = {"scope_id": root, "format": "markdown", "name": "Page"}
        key = (await owner.post(path, body))["id"]
        stepped = await http.post(
            base + "/v1/auth/step-up",
            json={"password": PASSWORD},
            headers={"Cookie": owner.cookie, CSRF_HEADER: owner.csrf},
        )
        assert stepped.status_code == 204
        owner.csrf = stepped.headers[CSRF_HEADER]
        cookies = stepped.headers.get_list("set-cookie")
        if cookies:
            owner.cookie = "; ".join(value.split(";", 1)[0] for value in cookies)
        issued = await owner.post(
            "/v1/tokens",
            {
                "name": "Library only",
                "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                "grants": [{"scope_pattern": root, "ops": ["library.read", "library.write"]}],
            },
        )
        token = issued["token"]
        headers = {"Authorization": "Bearer " + token}
        async with AsyncClient(trust_env=False) as agent:
            assert (
                await agent.get(base + f"/v1/library/{key}/content", headers=headers)
            ).status_code == 200
            for verb, url in (
                ("GET", path + "?scope_id=" + root),
                ("POST", path),
                ("GET", path + "/" + key),
                ("POST", path + "/" + key + "/snapshot"),
            ):
                assert (
                    await agent.request(
                        verb, base + url, headers=headers, json=body if url == path else None
                    )
                ).status_code == 403
        url = base.replace("http://", "ws://") + "/v1/ws"
        async with connect(
            url, subprotocols=["mantle.v1", "bearer." + token], proxy=None
        ) as socket:
            await socket.send(
                json.dumps({"op": "subscribe", "channels": [{"name": "document:" + key}]})
            )
            assert (await _next(socket, "error"))["code"] == "not_found"


@pytest.mark.integration
async def test_ephemeral_presence_requires_live_subscription(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        alice, bob = await _login_users(migrated_database, server, http)
        chat = await alice.post("/v1/conversations", {"title": "Review"})
        root = f"user:{next(iter(USERS))}"
        doc = await alice.post(
            "/v1/documents", {"scope_id": root, "format": "markdown", "name": "Sync"}
        )
        for ch in ("conversation:" + chat["id"], "document:" + doc["id"]):
            join = json.dumps({"op": "subscribe", "channels": [{"name": ch}]})
            frame = {
                "op": "presence",
                "ch": ch,
                "activity": "typing" if ch.startswith("conversation:") else "editing",
                "cursor": 9,
            }
            async with alice.socket() as one, alice.socket() as two, bob.socket() as foreign:
                await foreign.send(join)
                assert (await _next(foreign, "error"))["code"] == "not_found"
                await one.send(json.dumps(frame))
                assert (await _next(one, "error"))["code"] == "not_found"
                for socket in (one, two):
                    await socket.send(join)
                    await _next(socket, "subscribed")
                await one.send(json.dumps({**frame, "user_id": "someone"}))
                assert (await _next(one, "error"))["code"] == "validation_failed"
                await one.send(json.dumps(frame))
                single = await _next(one, "presence")
                assert "seq" not in single and single["bots"] == []
                assert single["users"] == [
                    {
                        "self": True,
                        "activity": frame["activity"],
                        "cursor": 9,
                        "id": str(next(iter(USERS))),
                    }
                ]
                await two.send(json.dumps({"op": "presence", "ch": ch}))
                joined = await _next(one, "presence")
                assert len(joined["users"]) == 2
                await two.send(json.dumps({"op": "unsubscribe", "channels": [{"name": ch}]}))
                assert await _next(one, "presence") == single
                await two.send(json.dumps(frame))
                assert (await _next(two, "error"))["code"] == "not_found"


@pytest.mark.integration
async def test_logged_out_session_cannot_publish_presence(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, _ = server
        observer, _ = await _login_users(migrated_database, server, http)
        sender, _ = await _login_users(migrated_database, server, http)
        # The dispatcher may publish conversation.created after the POST returns.
        # Fence that durable event before checking the first frame on either socket.
        async with observer.socket() as events:
            await events.send(json.dumps({"op": "subscribe", "channels": [{"name": "user"}]}))
            await _next(events, "subscribed")
            chat = await observer.post("/v1/conversations", {"title": "Active workspace"})
            created = await _next(events, "conversation.created")
            assert created["data"]["payload"]["conversation_id"] == chat["id"]
        ch = "conversation:" + chat["id"]
        join = json.dumps({"op": "subscribe", "channels": [{"name": ch}]})
        async with observer.socket() as live, sender.socket() as stale:
            for socket in (live, stale):
                await socket.send(join)
                await _next(socket, "subscribed")
            await live.send(json.dumps({"op": "presence", "ch": ch}))
            await _next(live, "presence")
            logged_out = await http.post(
                base + "/v1/auth/logout",
                headers={"Cookie": sender.cookie, CSRF_HEADER: sender.csrf},
            )
            assert logged_out.status_code == 204
            await stale.send(json.dumps({"op": "presence", "ch": ch, "activity": "typing"}))
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(stale.recv(), 5)
            assert stale.close_code == 4401
            # A ping on the remaining live socket fences any already queued announcement.
            await live.send(json.dumps({"op": "ping"}))
            reply = json.loads(await asyncio.wait_for(live.recv(), 5))
            assert reply["op"] == "pong"


@pytest.mark.integration
async def test_transfers_channel_requires_network_feature(
    migrated_database: DatabaseUrls, server: tuple[str, Any]
) -> None:
    async with AsyncClient(trust_env=False) as http:
        alice, _ = await _login_users(migrated_database, server, http)
        async with alice.socket() as socket:
            await socket.send(json.dumps({"op": "subscribe", "channels": [{"name": "transfers"}]}))
            assert (await _next(socket, "error"))["code"] == "not_found"


@pytest.mark.integration
async def test_transfer_progress_is_session_only_and_stops_at_logout(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
    alice_id, _ = USERS
    subscribe = json.dumps({"op": "subscribe", "channels": [{"name": "transfers"}]})
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, transfers=True) as server,
    ):
        base, app = server
        alice, bob = await _login_users(migrated_database, server, http)
        stepped = await http.post(
            base + "/v1/auth/step-up",
            json={"password": PASSWORD},
            headers={"Cookie": alice.cookie, CSRF_HEADER: alice.csrf},
        )
        assert stepped.status_code == 204
        alice.csrf = stepped.headers[CSRF_HEADER]
        cookies = stepped.headers.get_list("set-cookie")
        if cookies:
            alice.cookie = "; ".join(value.split(";", 1)[0] for value in cookies)
        issued = await alice.post(
            "/v1/tokens",
            {
                "name": "Device observer",
                "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                "grants": [
                    {"scope_pattern": f"user:{alice_id}", "ops": ["events.read", "devices.read"]}
                ],
            },
        )
        url = base.replace("http://", "ws://") + "/v1/ws"
        async with connect(
            url, subprotocols=["mantle.v1", "bearer." + issued["token"]], proxy=None
        ) as pat:
            await pat.send(subscribe)
            assert (await _next(pat, "error"))["code"] == "not_found"

        async def notify() -> None:
            db = await app.state.databases.get()
            async with db.tenant_transaction(TenantContext(alice_id)) as conn:
                await conn.execute("SELECT pg_notify('mantle_transfers', $1)", str(alice_id))

        async with alice.socket() as live, bob.socket() as other, alice.socket() as idle:
            for peer in (live, other):
                await peer.send(subscribe)
                assert await _next(peer, "subscribed") == {"op": "subscribed", "ch": "transfers"}
            await notify()
            assert await _next(live, "transfer.progress") == {
                "ch": "transfers",
                "type": "transfer.progress",
            }
            await other.send(json.dumps({"op": "ping"}))
            assert json.loads(await asyncio.wait_for(other.recv(), 5)) == {"op": "pong"}
            reply = await http.post(
                base + "/v1/auth/logout", headers={"Cookie": alice.cookie, CSRF_HEADER: alice.csrf}
            )
            assert reply.status_code == 204
            await idle.send(subscribe)
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(idle.recv(), 5)
            assert idle.close_code == 4401
            await notify()
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(live.recv(), 5)
            assert live.close_code == 4401


@pytest.mark.integration
async def test_a_bots_question_is_answered_with_a_tap(
    migrated_database: DatabaseUrls, server: tuple[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``ask_user`` offers its options as buttons; a tap is said as the owner's own words."""

    async def model(self: RouterCaller, ctx: Any, call: ModelCall) -> AsyncIterator[ModelPiece]:
        refs: tuple[CallRef, ...] = ()
        text = ""
        if "三个种子" in call.messages[-1].content:
            text = "复现完成"
        else:
            args = {"question": "跑几个种子？", "options": ["一个种子", "三个种子"]}
            refs = (CallRef("c2", "ask_user", json.dumps(args)),)
        yield ModelPiece("done", reply=ModelReply(text, refs, "scripted"))

    monkeypatch.setattr(RouterCaller, "stream", model)
    async with AsyncClient(trust_env=False) as http, asyncio.timeout(35):
        alice, bob = await _login_users(migrated_database, server, http)
        headers = {"Cookie": alice.cookie, CSRF_HEADER: alice.csrf}
        made = await alice.post(
            "/v1/bots",
            {"template": "general", "name": "实验员", "slug": "runner"},
            key=UUID(int=2560),
        )
        chat = await alice.post("/v1/conversations", {"bot_ids": [made["id"]]})
        path = alice.base + f"/v1/conversations/{chat['id']}"

        async def until(found: Any) -> dict[str, Any]:
            while True:
                rows = (await http.get(path + "/messages", headers=headers)).json()
                if row := next((m for m in rows if found(m)), None):
                    return dict(row)
                await asyncio.sleep(0.02)

        await alice.post(
            f"/v1/conversations/{chat['id']}/messages",
            {"content": [{"type": "text", "text": "复现 v3"}]},
            key=UUID(int=2562),
        )
        card = await until(lambda m: m["content"] and m["content"][0]["type"] == "choice")
        assert card["author_id"] == made["id"] and card["content"][0]["question_id"] == "question"
        labels = [(o["id"], o["label"]) for o in card["content"][0]["options"]]
        assert labels == [("o1", "一个种子"), ("o2", "三个种子")]
        choose = alice.base + f"/v1/messages/{card['id']}/choose"
        stranger = {"Cookie": bob.cookie, CSRF_HEADER: bob.csrf}
        assert (await http.post(choose, json={"option_id": "o2"})).status_code == 401
        for who, option, status in ((stranger, "o2", 404), (headers, "o7", 409)):
            reply = await http.post(choose, json={"option_id": option}, headers=who)
            assert reply.status_code == status, reply.text
        while (task := (await http.get(
            alice.base + f"/v1/tasks/{card['task_id']}", headers=headers
        )).json())["status"] != "waiting":  # fmt: skip
            await asyncio.sleep(0.02)
        assert task["waiting_on"] == "user"
        # A double tap answers once.
        taps = [http.post(choose, json={"option_id": "o2"}, headers=headers) for _ in range(2)]
        assert [r.status_code for r in await asyncio.gather(*taps)] == [202, 202]
        await until(lambda m: m["content"] and m["content"][0].get("text") == "复现完成")
        rows = (await http.get(path + "/messages", headers=headers)).json()
        said = [m for m in rows if m["reply_to"] == card["id"]]
        assert [(m["author_kind"], m["content"][0]["text"]) for m in said] == [("user", "三个种子")]
        late = await http.post(choose, json={"option_id": "o1"}, headers=headers)
        assert late.status_code == 409


@pytest.mark.integration
async def test_speaking_up_and_stopping_reach_a_bot_that_is_thinking(
    migrated_database: DatabaseUrls, server: tuple[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """0017 §5: over HTTP and the job queue, as the browser does it."""
    calls: list[str] = []

    async def model(self: RouterCaller, ctx: Any, call: ModelCall) -> AsyncIterator[ModelPiece]:
        calls.append(call.messages[-1].content)
        if len(calls) != 2:
            yield ModelPiece("token", f"第{len(calls)}次想")
            await asyncio.Event().wait()
        yield ModelPiece("done", reply=ModelReply("听到了", (), "scripted"))

    monkeypatch.setattr(RouterCaller, "stream", model)
    async with AsyncClient(trust_env=False) as http, asyncio.timeout(35):
        alice, bob = await _login_users(migrated_database, server, http)
        headers = {"Cookie": alice.cookie, CSRF_HEADER: alice.csrf}
        made = await alice.post(
            "/v1/bots",
            {"template": "general", "name": "助手", "slug": "helper"},
            key=UUID(int=2570),
        )
        chat = await alice.post("/v1/conversations", {"bot_ids": [made["id"]]})
        path = alice.base + f"/v1/conversations/{chat['id']}"
        keys = iter(range(2571, 2590))

        async def say(text: str, **more: Any) -> dict[str, Any]:
            body = {"content": [{"type": "text", "text": text}], **more}
            url = f"/v1/conversations/{chat['id']}/messages"
            return dict(await alice.post(url, body, key=UUID(int=next(keys))))

        async def work() -> list[dict[str, Any]]:
            return list((await http.get(path + "/work", headers=headers)).json())

        async def until(done: Any) -> None:
            while not await done():
                await asyncio.sleep(0.05)

        async def thinking() -> bool:
            return len(calls) == 1

        await say("写周报")
        await until(thinking)
        (row,) = await work()
        assert (row["status"], row["bot_id"], row["unread"]) == ("running", made["id"], [])
        assert row["started_at"]
        added = await say("只写三点")

        async def finished() -> bool:
            return not await work()

        await until(finished)
        assert "只写三点" in calls[1]
        rows = (await http.get(path + "/messages", headers=headers)).json()
        texts = [(m["content"][0]["text"], m["status"]) for m in rows if m["author_kind"] == "bot"]
        assert texts == [("第1次想", "complete"), ("听到了", "complete")]
        assert next(m for m in rows if m["id"] == added["id"])["task_id"] == row["task_id"]

        await say("再写一份", new_topic=True)

        async def again() -> bool:
            return len(calls) == 3

        await until(again)
        (row,) = await work()
        stop = alice.base + f"/v1/runs/{row['run_id']}/interrupt"
        stranger = {"Cookie": bob.cookie, CSRF_HEADER: bob.csrf}
        assert (await http.post(stop, headers=stranger)).status_code == 404
        assert (await http.post(stop, headers=headers)).status_code == 202

        async def stopped() -> bool:
            return [r["status"] for r in await work()] == ["waiting"]

        await until(stopped)
        rows = (await http.get(path + "/messages", headers=headers)).json()
        assert rows[-1]["content"][0]["text"].startswith("已停止")
        assert len(calls) == 3
