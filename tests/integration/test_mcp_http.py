"""External apps use Mantle over MCP with a personal access token (M7-04)."""

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any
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
ORIGIN = "https://mantle.example.test"


def _settings(migrated_database: DatabaseUrls, secrets: Path, features: set[str]) -> Settings:
    return Settings(
        database_url=SecretStr(migrated_database.app),
        database_pool_min_size=1,
        database_pool_max_size=2,
        secrets_dir=secrets,
        features=frozenset(features),
        public_url=ORIGIN,
        password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
    )


@pytest.mark.integration
async def test_tokens_see_and_use_only_the_tools_their_grants_cover(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> None:
    try:
        await _journey(migrated_database, tmp_path)
    finally:
        # The shared user fixture removes scopes, not memory: drop what this test wrote.
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.memory_items WHERE owner_id = %s", (OWNER,))


async def _journey(migrated_database: DatabaseUrls, tmp_path: Path) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(_settings(migrated_database, secrets, {"m1", "m2", "m7"}))
    transport = ASGITransport(app=app, client=("192.0.2.132", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=ORIGIN, transport=transport) as owner,
        AsyncClient(base_url=ORIGIN, transport=transport) as stranger,
        AsyncClient(base_url=ORIGIN, transport=transport) as external,
        asyncio.timeout(60),
    ):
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

        async def token(
            client: AsyncClient,
            csrf: dict[str, str],
            user: UUID,
            ops: list[str],
            *,
            exact: bool = False,
        ) -> dict[str, str]:
            made = await client.post(
                "/v1/tokens",
                json={
                    "name": "Desktop assistant",
                    "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                    "grants": [
                        {
                            "scope_pattern": f"user:{user}" if exact else f"user:{user}/**",
                            "ops": ops,
                        }
                    ],
                },
                headers=csrf,
            )
            assert made.status_code == 201, made.text
            return {"Authorization": "Bearer " + made.json()["token"]}

        async def rpc(
            headers: dict[str, str], method: str, params: dict[str, Any] | None = None, **extra: str
        ) -> Any:
            reply = await external.post(
                "/v1/mcp",
                json={"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}},
                headers=headers | extra,
            )
            return reply

        headers = await login(owner, OWNER)
        # Listing scopes creates the personal root, as the web app does on first visit.
        assert (await owner.get("/v1/scopes")).status_code == 200
        stranger_headers = await login(stranger, STRANGER)
        full = await token(
            owner,
            headers,
            OWNER,
            ["memory.recall", "memory.write", "records.read", "records.write", "experiments.read"],
        )
        readonly = await token(owner, headers, OWNER, ["records.read"])
        theirs = await token(
            stranger, stranger_headers, STRANGER, ["records.read", "records.write"]
        )

        # Cookies never reach MCP (the session's CSRF check refuses first), and web pages
        # from other origins are refused.
        browser = await owner.post("/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert browser.status_code == 403 and "result" not in browser.json()
        with_csrf = await owner.post(
            "/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=headers
        )
        assert with_csrf.status_code == 401
        assert (await rpc({}, "ping")).status_code == 401
        assert (await rpc(full, "ping", Origin="https://evil.example")).status_code == 403
        assert (await rpc(full, "ping", Origin=ORIGIN)).json()["result"] == {}

        started = (await rpc(full, "initialize", {"protocolVersion": "2025-03-26"})).json()[
            "result"
        ]
        assert started["protocolVersion"] == "2025-03-26"
        assert started["capabilities"] == {"tools": {"listChanged": False}}
        latest = (await rpc(full, "initialize", {"protocolVersion": "1999"})).json()["result"]
        assert latest["protocolVersion"] == "2025-06-18"
        note = await external.post(
            "/v1/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=full
        )
        assert note.status_code == 202 and not note.content

        names = [t["name"] for t in (await rpc(full, "tools/list")).json()["result"]["tools"]]
        assert names == [
            "memory_recall",
            "memory_remember",
            "records_query",
            "records_get",
            "records_create",
            "experiments_list",
            "experiments_get",
            "experiments_metrics",
        ]
        limited = (await rpc(readonly, "tools/list")).json()["result"]["tools"]
        assert [t["name"] for t in limited] == ["records_query", "records_get"]

        created = (
            await rpc(
                full,
                "tools/call",
                {
                    "name": "records_create",
                    "arguments": {"type": "note", "body": {"text": "From MCP"}},
                },
            )
        ).json()["result"]
        assert created["isError"] is False, created
        record = created["structuredContent"]
        assert record["body"]["text"] == "From MCP"

        found = (
            await rpc(
                readonly, "tools/call", {"name": "records_get", "arguments": {"id": record["id"]}}
            )
        ).json()["result"]
        assert found["structuredContent"]["id"] == record["id"]
        # A tool outside the token's grants is unknown to it; another owner's record is not found.
        hidden = await rpc(
            readonly,
            "tools/call",
            {"name": "records_create", "arguments": {"type": "note", "body": {}}},
        )
        assert hidden.json()["error"]["code"] == -32602
        other = (
            await rpc(
                theirs, "tools/call", {"name": "records_get", "arguments": {"id": record["id"]}}
            )
        ).json()["result"]
        assert other["isError"] is True and other["content"][0]["text"].startswith("not_found")
        assert "structuredContent" not in other
        wrong = await rpc(
            full, "tools/call", {"name": "records_get", "arguments": {"id": "x", "extra": 1}}
        )
        assert wrong.json()["error"]["message"] == "Unknown argument: extra"
        missing = await rpc(full, "tools/call", {"name": "records_get", "arguments": {}})
        assert missing.json()["error"]["message"] == "Missing argument: id"

        remembered = (
            await rpc(
                full,
                "tools/call",
                {"name": "memory_remember", "arguments": {"content": "Prefers dark plots"}},
            )
        ).json()["result"]
        assert remembered["isError"] is False, remembered
        item = remembered["structuredContent"]
        # Whatever an external app writes is untrusted and attributed to its token.
        assert item["trust"] == "untrusted"
        stored = await owner.get(f"/v1/memory/{item['id']}")
        assert stored.json()["trust"] == "untrusted"

        listed = (
            await rpc(full, "tools/call", {"name": "experiments_list", "arguments": {}})
        ).json()
        assert listed["result"]["isError"] is False
        assert (await rpc(full, "resources/list")).json()["error"]["code"] == -32601
        batch = await external.post(
            "/v1/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}], headers=full
        )
        assert batch.status_code == 400
        assert item["tier"] == "tentative"
        assert (
            await rpc(full, "ping", **{"MCP-Protocol-Version": "unsupported"})
        ).status_code == 400
        assert (
            await rpc(full, "ping", **{"MCP-Protocol-Version": "2025-06-18"})
        ).status_code == 200
        for bad in (
            {"id": [], "method": "ping"},
            {"id": True, "method": "ping"},
            {"id": 1, "method": "ping", "params": []},
            {},
        ):
            assert (
                await external.post("/v1/mcp", json={"jsonrpc": "2.0", **bad}, headers=full)
            ).status_code == 400
        for malformed in ("not-an-id", 123, None):
            invalid = await rpc(
                readonly, "tools/call", {"name": "records_get", "arguments": {"id": malformed}}
            )
            assert invalid.json()["error"]["code"] == -32602
        deep = (
            b'{"jsonrpc":"2.0","id":8,"method":"ping","params":{"x":'
            + b"[" * 31
            + b"0"
            + b"]" * 31
            + b"}}"
        )
        assert (await external.post("/v1/mcp", content=deep, headers=full)).status_code == 400
        assert (await external.post("/v1/mcp", content=b"x" * 1048577)).status_code == 401
        assert (
            await external.post("/v1/mcp", content=b"x" * 1048577, headers=full)
        ).status_code == 413
        exact = await token(
            owner, headers, OWNER, ["memory.recall", "tasks.read", "devices.read"], exact=True
        )
        recall = {"name": "memory_recall", "arguments": {"query": "plots"}}
        assert not (await rpc(exact, "tools/call", recall)).json()["result"]["isError"]
        recursive = {"name": "memory_recall", "arguments": {"query": "plots", "descendants": True}}
        assert (await rpc(exact, "tools/call", recursive)).json()["result"]["isError"]
        assert not (await rpc(full, "tools/call", recursive)).json()["result"]["isError"]
        for args in ({}, {"scope": f"user:{OWNER}/project:ungranted"}):
            denied = await rpc(exact, "tools/call", {"name": "tasks_list", "arguments": args})
            assert denied.json()["result"]["isError"]
        for tool, args in [
            ("tasks_list", {"scope": f"user:{OWNER}"}),
            ("devices_list", {"limit": 1}),
        ]:
            assert not (await rpc(exact, "tools/call", {"name": tool, "arguments": args})).json()[
                "result"
            ]["isError"]
        for tool, args in [
            ("records_create", {"type": "note", "body": {"text": "once"}}),
            ("memory_remember", {"content": "one idea"}),
        ]:
            create = {"name": tool, "arguments": args}
            replay_headers = {"Idempotency-Key": f"test-replay-mcp-{tool}"}
            first = (await rpc(full, "tools/call", create, **replay_headers)).json()["result"]
            second = (await rpc(full, "tools/call", create, **replay_headers)).json()["result"]
            assert first["structuredContent"]["id"] == second["structuredContent"]["id"]
        from unittest.mock import Mock

        app.state.mcp_burst = Mock()
        app.state.mcp_burst.retry_after.return_value = 5
        busy = await rpc(full, "ping")
        assert busy.status_code == 429 and busy.headers["Retry-After"] == "5"

    # Without the m7 feature there is no MCP endpoint at all.
    plain = create_app(_settings(migrated_database, secrets, {"m1", "m2"}))
    async with (
        plain.router.lifespan_context(plain),
        AsyncClient(base_url=ORIGIN, transport=ASGITransport(app=plain)) as client,
    ):
        assert (await client.post("/v1/mcp", json={})).status_code == 404
