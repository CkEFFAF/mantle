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
from mantle.gateway.app import create_app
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
            conn.execute("DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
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
        async with alice.socket() as ws:
            subscribe["channels"][0]["cursor"] = subscribed["seq"]
            await ws.send(json.dumps(subscribe))
            replay = await _next(ws, "message.created")
            assert replay["seq"] == delivered["seq"]
