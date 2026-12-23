"""Check personal provider accounts over HTTP against the provider simulator."""

import asyncio
import json
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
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
from mantle.gateway.app import create_app
from mantle.models.embedding import QWEN
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.providers import embedding_accounts_exist
from sim.provider import REJECTED_KEY
from sim.provider import app as provider_app

PASSWORD = "synthetic cherry sky and sandy fields"
KEY = "synthetic-test-credential"


@pytest.mark.integration
async def test_provider_check_sets_the_account_status(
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
    transport = ASGITransport(app=app, client=("192.0.2.119", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=provider_app)) as simulator,
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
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
            stranger_headers = await login(stranger, STRANGER)
            created = await owner.post(
                "/v1/providers",
                json={
                    "adapter": "openai_compat",
                    "label": "Simulator",
                    "base_url": "http://sim/v1",
                    "credential": KEY,
                },
                headers={**headers, "Idempotency-Key": str(UUID(int=1990))},
            )
            assert created.status_code == 201, created.text
            account = created.json()
            assert account["status"] == "unchecked"
            check = f"/v1/providers/{account['id']}/test"

            assert (await owner.post(check)).status_code == 403
            checked = await owner.post(check, headers=headers)
            assert checked.status_code == 200
            assert checked.json()["status"] == "ok" and "sim-chat" in checked.json()["models"]
            listed = (await owner.get("/v1/providers")).json()
            assert [(a["id"], a["status"]) for a in listed] == [(account["id"], "ok")]
            assert listed[0]["last_checked_at"] is not None

            assert (await stranger.post(check, headers=stranger_headers)).status_code == 404
            path = f"/v1/providers/{account['id']}"
            edit = {"version": listed[0]["version"], "label": "Updated simulator", "note": "Lab"}
            assert (await owner.patch(path, json=edit)).status_code == 403
            assert (
                await stranger.patch(path, headers=stranger_headers, json=edit)
            ).status_code == 404
            assert (await stranger.get("/v1/providers")).json() == []
            renamed = await owner.patch(path, headers=headers, json=edit)
            assert renamed.status_code == 200
            assert KEY not in renamed.text
            assert (await owner.patch(path, headers=headers, json=edit)).status_code == 409
            reread = (await owner.get("/v1/providers")).json()
            assert reread == [renamed.json()]
            assert reread[0]["label"] == edit["label"] and reread[0]["note"] == "Lab"
            assert reread[0]["version"] == listed[0]["version"] + 1
            for field in ("adapter", "base_url", "masked_hint", "allowed", "kind"):
                assert reread[0][field] == listed[0][field]
            assert (await owner.post(check, headers=headers)).json()["status"] == "ok"
            listed = reread

            catalog_path = "/admin/v1/models/openai_compat/sim%2Fchat"
            flags = {"tools": True, "json": True}
            denied = await stranger.put(catalog_path, json=flags, headers=stranger_headers)
            assert denied.status_code == 403
            with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
                conn.execute("UPDATE auth.users SET is_admin = true WHERE id = %s", (OWNER,))
            saved = await owner.put(catalog_path, json=flags, headers=headers)
            assert saved.status_code == 204, saved.text
            models = await owner.get("/v1/models")
            model = next(row for row in models.json() if row["model"] == "sim/chat")
            assert model["info"]["tools"] is True and model["enabled"] is True
            model_path = f"/v1/models/{account['id']}/sim%2Fchat"
            assert (await owner.patch(model_path, json={"enabled": False})).status_code == 403
            foreign = await stranger.patch(
                model_path, headers=stranger_headers, json={"enabled": False}
            )
            assert foreign.status_code == 404
            disabled = await owner.patch(model_path, json={"enabled": False}, headers=headers)
            assert disabled.status_code == 204, disabled.text
            models = await owner.get("/v1/models")
            assert (
                next(row for row in models.json() if row["model"] == "sim/chat")["enabled"] is False
            )

            changed = await owner.patch(
                f"/v1/providers/{account['id']}",
                json={"version": listed[0]["version"], "credential": REJECTED_KEY},
                headers=headers,
            )
            assert changed.status_code == 200, changed.text
            rejected = await owner.post(check, headers=headers)
            assert rejected.json() == {"status": "invalid", "models": []}
            assert (await owner.get("/v1/providers")).json()[0]["status"] == "invalid"
            replacement = {
                "version": changed.json()["version"],
                "base_url": "https://sim/v1",
                "credential": KEY,
            }
            rotated = await owner.patch(path, json=replacement, headers=headers)
            assert rotated.status_code == 200
            assert rotated.json()["status"] == "unchecked"
            assert rotated.json()["base_url"] == replacement["base_url"]
            assert (await owner.post(check, headers=headers)).json()["status"] == "ok"
            latest = await owner.get("/v1/providers")
            assert latest.json()[0]["status"] == "ok"
            assert KEY not in latest.text and REJECTED_KEY not in latest.text
            assert (await stranger.delete(path, headers=stranger_headers)).status_code == 404
            assert (await owner.delete(path, headers=headers)).status_code == 204
            assert (await owner.get("/v1/providers")).json() == []

            # A Cloudflare account serves semantic search only, at its own address only.
            address = f"https://api.cloudflare.com/client/v4/accounts/{'0a' * 16}/ai/v1"
            asked: list[Request] = []

            async def workers_ai(request: Request) -> Response:
                asked.append(request)
                if request.headers["Authorization"] != f"Bearer {KEY}":
                    return Response(403, json={"success": False})
                vector = [1.0] + [0.0] * 1023
                return Response(200, json={"data": [{"index": 0, "embedding": vector}]})

            cloudflare = {"adapter": "cloudflare", "label": "Search", "credential": KEY}
            write = {**headers, "Idempotency-Key": str(UUID(int=1991))}
            for wrong in ({}, {"base_url": "https://sim/v1"}, {"base_url": address + "/x"}):
                refused = await owner.post(
                    "/v1/providers", json={**cloudflare, **wrong}, headers=write
                )
                assert refused.status_code == 422 and KEY not in refused.text
            assert not await embedding_accounts_exist(db)
            made = await owner.post(
                "/v1/providers", json={**cloudflare, "base_url": address}, headers=write
            )
            assert made.status_code == 201, made.text
            assert await embedding_accounts_exist(db)
            search = f"/v1/providers/{made.json()['id']}"
            moved = await owner.patch(
                search, json={"version": 1, "base_url": "https://sim/v1"}, headers=headers
            )
            assert moved.status_code == 422
            async with AsyncClient(transport=MockTransport(workers_ai)) as cloud:
                original, app.state.embedding_http = app.state.embedding_http, cloud
                try:
                    tested = await owner.post(f"{search}/test", headers=headers)
                    assert tested.json() == {"status": "ok", "models": [QWEN]}
                    assert json.loads(asked[0].content)["input"] == ["Mantle"]
                    assert not [
                        m
                        for m in (await owner.get("/v1/models")).json()
                        if m["account_id"] == made.json()["id"]
                    ]
                    bad = await owner.patch(
                        search, json={"version": 1, "credential": REJECTED_KEY}, headers=headers
                    )
                    assert bad.status_code == 200
                    tested = await owner.post(f"{search}/test", headers=headers)
                    assert tested.json() == {"status": "invalid", "models": []}
                finally:
                    app.state.embedding_http = original
            assert not await embedding_accounts_exist(db)

            def go(request: Request) -> Response:
                model = {"id": "go/new", "type": "chat", "api": {"messages": {}}}
                return Response(200, json={"data": [*listing, model]})

            listing: list[dict[str, object]] = [
                {"id": "go/old", "type": "chat", "api": {"responses": {}}}
            ]
            added = await owner.post(
                "/v1/providers",
                json={"adapter": "opencode_go", "label": "Go", "credential": KEY},
                headers={**headers, "Idempotency-Key": str(UUID(int=1997))},
            )
            assert added.status_code == 201, added.text
            async with AsyncClient(transport=MockTransport(go)) as cloud:
                app.state.provider_http = cloud
                for expected in (["go/new", "go/old"], ["go/new"]):
                    tested = await owner.post(
                        f"/v1/providers/{added.json()['id']}/test", headers=headers
                    )
                    assert tested.json() == {"status": "ok", "models": expected}
                    offered = (await owner.get("/v1/models")).json()
                    # A model the provider stopped listing is no longer offered.
                    assert sorted(m["model"] for m in offered) == expected
                    assert {m["info"]["listed"] for m in offered} == {True}
                    listing.clear()
                app.state.provider_http = simulator
            shared = await owner.post(
                "/admin/v1/providers", json={**cloudflare, "base_url": address}, headers=headers
            )
            assert shared.status_code == 422
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM admin.models WHERE adapter = 'opencode_go'"
                " OR (adapter = 'openai_compat' AND model = 'sim/chat')"
            )
            conn.execute(
                "DELETE FROM public.provider_accounts WHERE owner_id = ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )
            conn.execute(
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])"
                " AND type LIKE 'provider.%%'",
                ([OWNER, STRANGER],),
            )
