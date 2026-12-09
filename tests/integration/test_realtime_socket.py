"""Deliver events over /v1/ws with session authentication, scope checks and cursors."""

from collections.abc import Iterator
from functools import partial
from pathlib import Path
from uuid import UUID

import httpx
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect

from mantle.auth.sessions import CSRF_HEADER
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
            conn.execute("DELETE FROM public.records WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) "
                "AND parent_id IS NOT NULL",
                (owners,),
            )
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM auth.users WHERE id = ANY(%s::uuid[])", (owners,))


@pytest.mark.integration
def test_events_reach_subscribed_sockets(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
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
    with TestClient(app, base_url=ORIGIN) as client:
        jars: dict[UUID, httpx.Cookies] = {}
        headers: dict[UUID, dict[str, str]] = {}
        for user_id, name in USERS.items():
            digest = client.portal.call(
                partial(
                    app.state.password_hasher.hash_new,
                    PASSWORD,
                    username=name,
                    email=f"{name}@example.test",
                )
            )
            with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
                conn.execute(
                    "UPDATE auth.users SET password_hash = %s WHERE id = %s", (digest, user_id)
                )
            client.cookies = httpx.Cookies()
            reply = client.post("/v1/auth/login", json={"login": name, "password": PASSWORD})
            assert reply.status_code == 200
            headers[user_id] = {CSRF_HEADER: reply.json()["csrf_token"]}
            jars[user_id] = httpx.Cookies(client.cookies)
        alice_id, bob_id = USERS

        def act_as(user_id: UUID) -> TestClient:
            client.cookies = httpx.Cookies(jars[user_id])
            return client

        def next_event(ws: object, event_type: str) -> dict[str, object]:
            for _ in range(20):
                message: dict[str, object] = ws.receive_json()  # type: ignore[attr-defined]
                if message.get("type") == event_type:
                    return message
            raise AssertionError(f"no {event_type} event")

        alice = act_as(alice_id)
        project = alice.post(
            "/v1/scopes",
            json={"parent": f"user:{alice_id}", "kind": "project", "slug": "live"},
            headers=headers[alice_id],
        ).json()["id"]

        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect("/v1/ws", headers={"origin": "https://evil.test"}) as ws:
                ws.receive_json()
        assert refused.value.code == 4401

        with client.websocket_connect("/v1/ws", headers={"origin": ORIGIN}) as ws:
            ws.send_json({"op": "subscribe", "channels": [{"name": f"scope:{project}"}]})
            assert ws.receive_json()["op"] == "subscribed"
            created = client.post(
                "/v1/records",
                json={"scope": project, "type": "note", "body": {"text": "Live note"}},
                headers=headers[alice_id],
            )
            assert created.status_code == 201
            event = next_event(ws, "record.created")
            assert event["ch"] == f"scope:{project}"
            assert event["data"]["payload"]["record_id"] == created.json()["id"]  # type: ignore[index]
            first_seq = str(event["seq"])
            client.post(
                "/v1/records",
                json={"scope": project, "type": "note", "body": {"text": "Second"}},
                headers=headers[alice_id],
            )
            second = next_event(ws, "record.created")
            assert EventPosition.decode(str(second["seq"])) > EventPosition.decode(first_seq)
            ws.send_json({"op": "ping"})
            for _ in range(20):
                if ws.receive_json().get("op") == "pong":
                    break
            else:
                raise AssertionError("no pong")
        with client.websocket_connect("/v1/ws", headers={"origin": ORIGIN}) as ws:
            ws.send_json(
                {
                    "op": "subscribe",
                    "channels": [{"name": f"scope:{project}", "cursor": first_seq}],
                }
            )
            assert ws.receive_json()["op"] == "subscribed"
            replayed = next_event(ws, "record.created")
            assert replayed["seq"] == second["seq"]

        bob = act_as(bob_id)
        with bob.websocket_connect("/v1/ws", headers={"origin": ORIGIN}) as ws:
            ws.send_json({"op": "subscribe", "channels": [{"name": f"scope:{project}"}]})
            assert ws.receive_json() == {
                "op": "error",
                "code": "not_found",
                "ch": f"scope:{project}",
            }
            ws.send_json({"op": "subscribe", "channels": [{"name": "user"}]})
            assert ws.receive_json()["op"] == "subscribed"
            act_as(alice_id).post(
                "/v1/records",
                json={"scope": project, "type": "note", "body": {"text": "Private"}},
                headers=headers[alice_id],
            )
            bob = act_as(bob_id)
            assert bob.get("/v1/scopes").status_code == 200
            bob.post(
                "/v1/scopes",
                json={"parent": f"user:{bob_id}", "kind": "project", "slug": "own"},
                headers=headers[bob_id],
            )
            mine = ws.receive_json()
            # Alice's private record is never delivered; Bob's own event is the first one.
            assert mine["type"] == "scope.created"
            assert mine["data"]["owner_id"] == str(bob_id)
