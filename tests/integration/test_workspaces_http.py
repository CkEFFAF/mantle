"""Workspace provisioning over HTTP (0007 §3)."""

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
async def test_workspace_bootstrap_http(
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

            assert (await owner.get("/v1/workspaces")).status_code == 401
            assert (await owner.post("/v1/workspaces/bootstrap")).status_code == 401
            headers = await login(owner, OWNER, step_up=False)
            await login(stranger, STRANGER, step_up=False)
            assert (
                await owner.post("/v1/workspaces/bootstrap")
            ).status_code == 403  # no CSRF header

            before = (await owner.get("/v1/workspaces")).json()
            assert [w["key"] for w in before] == ["research", "learning", "daily"]
            assert all(w["group_id"] is None and not w["bot_ids"] for w in before)

            made = await owner.post("/v1/workspaces/bootstrap", headers=headers)
            assert made.status_code == 200, made.text
            spaces = made.json()
            assert all(w["group_id"] and w["bot_ids"] and "group" in w["created"] for w in spaces)
            bots = (await owner.get("/v1/bots")).json()
            assert len(bots) == sum(len(w["bot_ids"]) for w in spaces) == 13
            assert {b["projects"][0] for b in bots} == {w["hub_id"] for w in spaces}

            # Re-read the persisted policy through the owner-only bot endpoint.
            for slug, role, expected in (
                ("research-partner", "research@1", "allow"),
                ("lab-runner", "lab@1", "allow"),
                ("code-helper", "coding@1", "ask"),
            ):
                member = next(b for b in bots if b["slug"] == slug)
                assert member["role"] == role
                rules = {r["action"]: r["decision"] for r in member["permission_mode"]["rules"]}
                assert len(rules) == 9
                assert rules["research.finding.write"] == expected
                assert rules["research.test_eval.request"] == (
                    "ask" if slug == "lab-runner" else "deny"
                )
                assert rules["research.stop_rule.write"] == "deny"

            again = (await owner.post("/v1/workspaces/bootstrap", headers=headers)).json()
            assert all(not w["created"] for w in again)
            assert [w["group_id"] for w in again] == [w["group_id"] for w in spaces]
            assert len((await owner.get("/v1/bots")).json()) == 13

            # Another account sees only its own (empty) workspaces and none of the owner's chats.
            theirs = (await stranger.get("/v1/workspaces")).json()
            assert all(not w["bot_ids"] and w["group_id"] is None for w in theirs)
            for space in spaces:
                reply = await stranger.get(f"/v1/conversations/{space['group_id']}")
                assert reply.status_code == 404
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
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
