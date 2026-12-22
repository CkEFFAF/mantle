"""Inviting people into a chat over HTTP, with the real relay worker in between."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER, USERS, VIEWER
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

PASSWORD = "synthetic cherry sky and sandy fields"
ORIGIN = "https://mantle.example.test"


class Person:
    def __init__(self, client: AsyncClient, headers: dict[str, str]) -> None:
        self.client, self.headers, self.sent = client, headers, 0

    async def get(self, path: str) -> Any:
        reply = await self.client.get(path)
        assert reply.status_code == 200, reply.text
        return reply.json()

    async def send(self, method: str, path: str, body: object = None) -> Response:
        return await self.client.request(method, path, json=body, headers=self.headers)

    async def say(self, chat: str, text: str, reply_to: str | None = None) -> dict[str, Any]:
        self.sent += 1
        key = str(uuid5(UUID(int=98), f"{id(self)}:{self.sent}"))
        reply = await self.client.post(
            f"/v1/conversations/{chat}/messages",
            json={"content": [{"type": "text", "text": text}], "reply_to": reply_to},
            headers={**self.headers, "Idempotency-Key": key},
        )
        assert reply.status_code == 201, reply.text
        result: dict[str, Any] = reply.json()
        return result

    async def sees(self, chat: str, text: str) -> dict[str, Any]:
        while True:
            for message in await self.get(f"/v1/conversations/{chat}/messages"):
                if message["content"] and message["content"][0].get("text") == text:
                    found: dict[str, Any] = message
                    return found
            await asyncio.sleep(0.05)


@pytest.fixture
def room_people(migrated_database: DatabaseUrls, group_db: Database) -> Iterator[None]:
    """The shared accounts; what this test makes for them goes before they do."""
    yield
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for statement in (
            "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.triggers WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.workspaces WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
        ):
            conn.execute(statement, (list(USERS),))
        conn.execute("DELETE FROM auth.rate_buckets WHERE key LIKE 'chat:invite:%'")


@pytest.mark.integration
async def test_two_people_share_a_chat(
    migrated_database: DatabaseUrls, room_people: None, tmp_path: Path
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
    transport = ASGITransport(app=app, client=("192.0.2.198", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=ORIGIN, transport=transport) as one,
        AsyncClient(base_url=ORIGIN, transport=transport) as two,
        AsyncClient(base_url=ORIGIN, transport=transport) as three,
        asyncio.timeout(45),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, user_id: UUID) -> Person:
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
            return Person(client, {CSRF_HEADER: reply.json()["csrf_token"]})

        host, guest = await login(one, OWNER), await login(two, STRANGER)
        other = await login(three, VIEWER)
        spaces = (await host.send("POST", "/v1/workspaces/bootstrap")).json()
        await guest.send("POST", "/v1/workspaces/bootstrap")
        research = next(w for w in spaces if w["key"] == "research")
        chat = research["group_id"]
        members = f"/v1/conversations/{chat}/members"
        invitations = f"/v1/conversations/{chat}/invitations"

        alone = await host.get(members)
        assert alone["host"] and [p["name"] for p in alone["people"]] == [USERS[OWNER]]
        assert len(alone["people"][0]["bots"]) == len(research["bot_ids"])
        assert (await two.get(members)).status_code == 404
        assert (await two.post(invitations, json={})).status_code == 403  # No CSRF token.
        assert (await guest.send("POST", invitations, {})).status_code == 404
        assert (await host.send("POST", invitations, {"username": "no_body"})).status_code == 404
        assert (await host.send("POST", invitations, {"max_uses": 99})).status_code == 422

        invited = await host.send("POST", invitations, {"username": USERS[STRANGER]})
        assert invited.status_code == 201 and invited.json()["code"] is None
        [waiting] = await guest.get("/v1/conversation-invitations")
        assert waiting["host_name"] == USERS[OWNER] and waiting["code"] is None
        path = f"/v1/conversation-invitations/{waiting['id']}"
        assert (await other.send("POST", path + "/accept", {})).status_code == 404
        bots = await guest.get("/v1/bots")
        foreign = {"bot_ids": research["bot_ids"][:1]}
        assert (await guest.send("POST", path + "/accept", foreign)).status_code == 422
        bring = {"bot_ids": [bots[0]["id"]], "bots_open": True}
        joined = await guest.send("POST", path + "/accept", bring)
        assert joined.status_code == 200, joined.text
        copy = joined.json()["conversation_id"]
        assert not joined.json()["host"] and copy != chat

        people = {p["name"]: p for p in (await host.get(members))["people"]}
        brought = people[USERS[STRANGER]]
        assert brought["bots_open"] and [b["id"] for b in brought["bots"]] == [bots[0]["id"]]
        listed = {c["id"]: c for c in await guest.get("/v1/conversations")}
        assert listed[copy]["shared"] and listed[copy]["kind"] == "group"

        said = await host.say(chat, "先看第三节")
        assert said["author_name"] is None
        seen = await guest.sees(copy, "先看第三节")
        assert seen["author_name"] == USERS[OWNER] and seen["trust"] == "untrusted"
        await guest.say(copy, "好的", reply_to=seen["id"])
        back = await host.sees(chat, "好的")
        assert back["reply_to"] == said["id"] and back["author_name"] == USERS[STRANGER]
        # People talking to each other puts nobody's bots to work.
        await asyncio.sleep(0.6)
        for person in (host, guest):
            assert not (await person.get("/v1/tasks"))
        await host.say(chat, f"@{USERS[STRANGER]}/{bots[0]['name']} 总结一下")
        while not (tasks := await guest.get("/v1/tasks")):
            await asyncio.sleep(0.05)
        assert tasks[0]["bot_id"] == bots[0]["id"]
        assert not (await host.get("/v1/tasks"))

        rename = {"version": listed[copy]["version"], "title": "我来改"}
        refused = await guest.send("PATCH", f"/v1/conversations/{copy}", rename)
        assert refused.status_code == 422
        current = await host.get(f"/v1/conversations/{chat}")
        renamed = {"version": current["version"], "title": "论文讨论"}
        assert (await host.send("PATCH", f"/v1/conversations/{chat}", renamed)).status_code == 200
        assert (await guest.get(f"/v1/conversations/{copy}"))["title"] == "论文讨论"
        closed = await guest.send(
            "PATCH", f"/v1/conversations/{copy}/members/me", {"bots_open": False}
        )
        assert not next(p for p in closed.json()["people"] if p["me"])["bots_open"]

        coded = (await host.send("POST", invitations, {"max_uses": 2})).json()
        assert coded["code"]
        pending = (await host.get(members))["invitations"]
        assert [i["id"] for i in pending] == [coded["id"]] and pending[0]["code"] is None
        wrong = {"code": "nope"}
        accept = "/v1/conversation-invitations/accept"
        assert (await other.send("POST", accept, wrong)).status_code == 404
        third = await other.send("POST", accept, {"code": coded["code"]})
        assert third.status_code == 200, third.text
        assert len(third.json()["people"]) == 3
        revoke = f"/v1/conversation-invitations/{coded['id']}"
        assert (await guest.send("DELETE", revoke)).status_code == 404
        assert (await host.send("DELETE", revoke)).status_code == 204
        assert (await guest.send("DELETE", f"{members}/{VIEWER}")).status_code == 404
        assert (await host.send("DELETE", f"{members}/{VIEWER}")).status_code == 204
        left = await guest.send("DELETE", f"/v1/conversations/{copy}/members/{STRANGER}")
        assert left.status_code == 204
        assert (await guest.get(f"/v1/conversations/{copy}"))["archived_at"]
        again = await host.send("POST", invitations, {"username": USERS[STRANGER]})
        declined = f"/v1/conversation-invitations/{again.json()['id']}/decline"
        assert (await guest.send("POST", declined)).status_code == 204
        assert await guest.get("/v1/conversation-invitations") == []

        own = await host.send("POST", "/v1/conversations", {"kind": "group", "title": "周末读书"})
        assert own.status_code == 201 and own.json()["kind"] == "group"
