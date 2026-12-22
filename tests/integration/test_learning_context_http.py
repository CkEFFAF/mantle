"""Trace learning.known through an authenticated, in-process context preview."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_learning_store import ME, uid
from test_learning_store import learning_db as learning_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.models.gateway import ModelRouter
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_protocol import Link, Membership, Node, Space
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import AccessFilter
from mantle.substrate.memory_protocol import MemoryChanges, Readers


@pytest.mark.integration
async def test_learning_coach_preload_and_live_withdrawal(
    migrated_database: DatabaseUrls,
    learning_db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_model(*args: object, **kwargs: object) -> None:
        pytest.fail("The preview must not call a model")

    monkeypatch.setattr(RouterCaller, "stream", no_model)
    origin = "https://preview.example.test"
    clock = SystemClock()
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    auth = PostgresAuthStore(learning_db)
    user = await auth.user_by_id(OWNER)
    assert user
    store = PostgresLearningStore(learning_db)
    now = clock.now()
    space = await store.save_space(ME, Space(uid(61), "Signals"), now)
    point = await store.save_node(ME, Node(uid(62), "Correlation", gist="private definition"), now)
    await store.set_membership(ME, Membership(space.id, point.id, state="joined"), now)
    for i, label in enumerate(("Dot product", "bank account")):
        node = await store.save_node(ME, Node(uid(63 + i), label, known_state="confirmed"), now)
        await store.set_membership(ME, Membership(space.id, node.id, role="anchor"), now)
        await store.save_link(
            ME, Link(uid(66 + i), node.id, point.id, "pre", note="private note"), now
        )

    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url=origin) as client,
            asyncio.timeout(30),
        ):
            while await app.state.databases.get() is None:
                await asyncio.sleep(0.01)
            phrase = "synthetic quiet red moon over the park"
            digest = await app.state.password_hasher.hash_new(
                phrase, username=user.username, email=user.email
            )
            await auth.update_user(OWNER, {"password_hash": digest})
            login = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": phrase}
            )
            assert login.status_code == 200
            headers = {CSRF_HEADER: login.json()["csrf_token"]}
            rows = await client.post("/v1/workspaces/bootstrap", headers=headers)
            assert rows.status_code == 200
            learning = next(w for w in rows.json() if w["key"] == "learning")
            bots = (await client.get("/v1/bots")).json()
            coach = next(b["id"] for b in bots if b["slug"] == "study-coach")
            other = next(k for k in learning["bot_ids"] if k != coach)

            async def preview(bot_id: str) -> str:
                reply = await client.post(
                    "/v1/context/preview",
                    headers=headers,
                    json={
                        "bot_id": bot_id,
                        "conversation_id": learning["group_id"],
                        "query": "Explain correlation",
                    },
                )
                assert reply.status_code == 200, reply.json().get("error", {}).get("code")
                assert all(
                    s not in reply.text
                    for s in ("private note", "private definition", "bank account")
                )
                return reply.text

            # A configured 4K model cannot accommodate the full learning tool catalogue.
            # A budget denial must not disclose the graph.
            monkeypatch.setattr(
                ModelRouter, "context_budget", AsyncMock(return_value=((4096,), 3.0))
            )
            denied = await client.post(
                "/v1/context/preview",
                headers=headers,
                json={
                    "bot_id": coach,
                    "conversation_id": learning["group_id"],
                    "query": "Explain correlation",
                },
            )
            assert denied.status_code == 422
            assert "context preview budget" in denied.text
            assert "Dot product" not in denied.text
            # Simulate a configured 32K model while retaining the complete tool catalogue.
            monkeypatch.setattr(
                ModelRouter, "context_budget", AsyncMock(return_value=((32768,), 3.0))
            )
            answer = await preview(coach)
            assert "Dot product" in answer and "learning.known:" in answer
            assert "Dot product" not in await preview(other)
            await store.remove_membership(ME, space.id, point.id)
            assert "Dot product" not in await preview(coach)
            await store.set_membership(ME, Membership(space.id, point.id, state="joined"), now)
            assert "Dot product" in await preview(coach)
            memory = PostgresMemoryStore(learning_db, PostgresEventLog(learning_db, clock))
            hub = f"user:{OWNER}/domain:learning/project:hub"
            [entry] = await memory.list_items(ME, hub, kinds=("knowledge",))
            assert (await memory.get(ME, entry.id, bot_id=UUID(coach))) == entry
            assert await memory.get(ME, entry.id, bot_id=UUID(other)) is None
            assert not await store.known_relations(ME, "correlation", bot_id=UUID(other))
            ledger = PostgresMemoryAccessLog(learning_db)
            audit = await ledger.page(ME, AccessFilter(memory_id=entry.id, op="recall"))
            projections = [row for row in audit if row.reason == "learning_projection"]
            assert projections and all(row.actor.id == UUID(coach) for row in projections)
            assert all(row.memory_ids == (entry.id,) and row.scope_id == hub for row in projections)
            assert "correlation" not in repr(projections)
            # Filtering the coach should revoke only the bot's view.
            await memory.update(
                ME, entry.id, MemoryChanges(readers=Readers("none")), entry.version, now
            )
            assert not await store.known_relations(ME, "correlation", bot_id=UUID(coach))
            assert await store.known_relations(ME, "correlation")
            assert "Dot product" not in await preview(coach)
            await store.remove_membership(ME, space.id, point.id)
            assert "Dot product" not in await preview(coach)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.memory_lineage WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.conversations WHERE owner_id=%s", (OWNER,))
            conn.execute(
                "DELETE FROM public.memory_items WHERE owner_id=%s AND kind='knowledge'", (OWNER,)
            )
            conn.execute("DELETE FROM public.bots WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.events WHERE owner_id=%s", (OWNER,))
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id=%s AND kind IN ('agent','project','domain')",
                (OWNER,),
            )
