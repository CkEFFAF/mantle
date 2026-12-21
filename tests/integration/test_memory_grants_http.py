"""Owner view, bot simulation and browser-only consent (W-06)."""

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

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_sensitive_grants_browser_http(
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
    transport = ASGITransport(app=app, client=("192.0.2.122", 12345))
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

            async def login(
                client: AsyncClient, user_id: UUID, *, step_up: bool = True
            ) -> dict[str, str]:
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
                if not step_up:
                    return {CSRF_HEADER: reply.json()["csrf_token"]}
                stepped = await client.post(
                    "/v1/auth/step-up",
                    json={"password": PASSWORD},
                    headers={CSRF_HEADER: reply.json()["csrf_token"]},
                )
                assert stepped.status_code == 204
                return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

            api = "/v1/memory"
            queue = api + "/sensitive-grants"
            assert (await owner.get(queue)).status_code == 401
            headers = await login(owner, OWNER, step_up=False)
            outside = await login(stranger, STRANGER, step_up=False)
            spaces = (await owner.post("/v1/workspaces/bootstrap", headers=headers)).json()
            bot, second = spaces[0]["bot_ids"][:2]
            root = f"user:{OWNER}"
            draft = {
                "scope": root,
                "content": "anemone example",
                "sensitivity": "sensitive",
                "readers": {"mode": "bots", "bot_ids": [bot]},
            }
            created = await owner.post(
                api, json=draft, headers={**headers, "Idempotency-Key": "create-consent-0001"}
            )
            assert created.status_code == 201, created.text
            item = created.json()
            assert item["readers"] == draft["readers"]
            path = f"{api}/{item['id']}"
            grant = path + "/sensitive-grants"
            grant_body = {"mode": "always", "bot_id": bot, "version": 1}
            assert (await owner.get(path)).json()["sensitivity"] == "sensitive"
            assert (await owner.get(api + "/access")).json()["items"][0]["id"] == item["id"]
            assert (await owner.get(api + "/access?workspace=research")).json()["items"] == []
            assert (
                await stranger.get(api + "/access?workspace=" + spaces[0]["id"])
            ).status_code == 404
            assert (await owner.get(api + "/access?limit=0")).status_code == 422
            hub = spaces[0]["hub_id"]
            domain = await owner.post(
                api,
                json={**draft, "scope": hub},
                headers={**headers, "Idempotency-Key": "create-consent-0002"},
            )
            assert domain.status_code == 201
            assert (await owner.get(api + "/access?workspace=research")).json()["items"][0][
                "id"
            ] == domain.json()["id"]
            assert (await owner.get(api + "/access?workspace=learning")).json()["items"] == []
            page = (await owner.get(api + "/access?limit=1")).json()
            assert page["next_cursor"] is not None
            page2 = (
                await owner.get(api + "/access", params={"cursor": page["next_cursor"]})
            ).json()
            assert page2["items"][0]["id"] != page["items"][0]["id"]
            personal = api + "/access?bot_id=" + bot
            assert (await owner.get(personal)).json()["items"] == []
            assert (await stranger.get(personal)).status_code == 404
            assert (await owner.get(api + "/access?bot_id=invalid")).status_code == 422
            assert (await owner.get(personal + "&workspace=learning")).status_code == 404
            bot_scope = (await owner.get("/v1/bots/" + bot)).json()["scope_id"]
            private = await owner.post(
                api,
                json={"scope": bot_scope, "content": "private fixture"},
                headers={**headers, "Idempotency-Key": "create-private-0001"},
            )
            assert private.status_code == 201
            assert (await owner.get(api + "/access?bot_id=" + second)).json()["items"] == []
            private_page = (await owner.get(personal + "&workspace=research")).json()
            assert [m["id"] for m in private_page["items"]] == [private.json()["id"]]
            info = (await owner.get("/v1/bots/" + bot + "/capabilities")).json()
            assert info["memory"]["private_count"] == 1
            assert "private fixture" not in str(info)
            assert (await stranger.get(path)).status_code == 404
            target = {"memory_id": item["id"]}
            assert (await owner.get(queue, params=target)).json() == []
            assert (await stranger.get(queue, params=target)).status_code == 404
            assert (await stranger.post(grant, json=grant_body, headers=outside)).status_code == 404
            assert (await stranger.get(queue)).json() == []
            assert (
                await stranger.post(grant, json={"mode": "once", "bot_id": bot}, headers=outside)
            ).status_code == 404
            assert (await owner.post(grant, json=grant_body)).status_code == 403
            rejected = await owner.post(grant, json=grant_body, headers=headers)
            assert (
                rejected.status_code == 401
                and rejected.json()["error"]["code"] == "step_up_required"
            )
            assert (
                await owner.post(grant, json={"mode": "once", "bot_id": bot}, headers=headers)
            ).status_code == 404
            assert (
                await owner.post(grant, json={"mode": "allow", "bot_id": bot}, headers=headers)
            ).status_code == 422

            async def hits(selected=None):
                body = {"scopes": [root], "query": "anemone", "descendants": False}
                if selected:
                    body["bot_id"] = selected
                res = await owner.post(api + "/recall", json=body, headers=headers)
                assert res.status_code == 200, res.text
                return [row["memory"]["id"] for row in res.json()]

            assert await hits() == [item["id"]]
            assert await hits(bot) == []
            step = await owner.post(
                "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
            )
            assert step.status_code == 204
            headers = {CSRF_HEADER: step.headers[CSRF_HEADER]}
            assert (await owner.post(grant, json=grant_body, headers=headers)).status_code == 204
            assert await hits(bot) == [item["id"]]
            assert await hits(second) == []
            current = await owner.get(queue)
            assert current.headers["Cache-Control"] == "no-store"
            assert len(current.json()) == 1 and "anemone" not in current.text
            assert (await stranger.get(queue)).json() == []
            assert (
                await owner.post(grant, json={"mode": "revoke", "bot_id": bot}, headers=headers)
            ).status_code == 204
            assert await hits(bot) == []
            assert (await owner.post(grant, json=grant_body, headers=headers)).status_code == 204
            patch = {"readers": {"mode": "none"}, "version": 1}
            assert (await stranger.patch(path, json=patch, headers=outside)).status_code == 404
            assert (
                await owner.patch(
                    path, json={"readers": {"mode": "bots"}, "version": 1}, headers=headers
                )
            ).status_code == 422
            assert (await owner.patch(path, json=patch, headers=headers)).status_code == 200
            assert (await owner.patch(path, json=patch, headers=headers)).status_code == 409
            assert (await owner.get(queue)).json() == []
            assert (
                await owner.patch(path, json={"readers": None, "version": 2}, headers=headers)
            ).status_code == 200
            assert await hits(bot) == []
            assert (await owner.post(grant, json=grant_body, headers=headers)).status_code == 409
            assert (
                await owner.patch(
                    path, json={"sensitivity": "personal", "version": 3}, headers=headers
                )
            ).status_code == 200
            assert await hits(second) == [item["id"]]
            assert (
                await owner.patch(
                    path, json={"readers": {"mode": "none"}, "version": 4}, headers=headers
                )
            ).status_code == 200
            assert await hits(second) == []
            assert await hits() == [item["id"]]
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            conn.execute("DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute("DELETE FROM public.triggers WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute(
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])", owners
            )
            conn.execute("DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", owners)
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project', 'domain')",
                owners,
            )
