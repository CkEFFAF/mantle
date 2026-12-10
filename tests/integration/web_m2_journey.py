"""Browser exit journey against the packaged Web client and a loopback gateway."""

import asyncio
import json
import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
import uvicorn
from conftest import DatabaseUrls
from httpx2 import AsyncClient, MockTransport, Request, Response
from pydantic import SecretStr
from test_device_links import _loopback_socket

from mantle.auth.passwords import PasswordHasher
from mantle.core.clock import SystemClock
from mantle.core.secrets import init_secrets, load_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.auth_protocol import UserRecord
from mantle.substrate.database import Database
from mantle.substrate.providers import PostgresInstanceProviderStore
from mantle.substrate.providers_protocol import CatalogModel

WEB = Path(__file__).resolve().parents[2] / "clients" / "web"
USERNAME = "m2_journey"
PASSWORD = "synthetic riverbank sunset and spruce trees"
MODEL = "fixture-research-model"
PARALLEL = (
    "Review the inventory",
    "Compare the samples",
    "Check the timeline",
    "Write the appendix",
)
OTHER = "Summarize the archive"
AMBIGUOUS = "Can you update that?"


@dataclass(slots=True)
class ProviderReport:
    release: asyncio.Event = field(default_factory=asyncio.Event)
    started: dict[str, set[str]] = field(default_factory=dict)
    calls: int = 0
    completed: int = 0
    cancelled: set[str] = field(default_factory=set)

    async def request(self, request: Request) -> Response:
        assert request.url.host == "opencode.ai"
        assert request.headers["User-Agent"] == "Mantle"
        if request.url.path == "/inference/go/v1/models":
            return Response(200, json={"data": [{"id": MODEL}]})
        if request.url.path == "/inference/go/v1/usage":
            return Response(200, json={"usage": {"rolling": {"status": "ok", "percent": 12}}})
        assert request.url.path == "/inference/go/openai/v1/chat/completions"
        payload = json.loads(await request.aread())
        assert payload["model"] == MODEL
        message = next(item["content"] for item in payload["messages"] if item["role"] == "user")
        self.started.setdefault(message, set()).add(request.headers["x-opencode-session"])
        self.calls += 1
        if payload.get("response_format") == {"type": "json_object"}:
            answer = json.dumps(
                {
                    "decision": "new_task",
                    "task_id": None,
                    "confidence": 0.2 if message == AMBIGUOUS else 0.99,
                }
            )
        else:
            if message in PARALLEL:
                try:
                    await self.release.wait()
                except asyncio.CancelledError:
                    self.cancelled.add(message)
                    raise
            answer = f"Verified response for {message}."
        self.completed += 1
        parts = (
            {"choices": [{"delta": {"content": answer}}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 1200,
                    "completion_tokens": 300,
                    "prompt_tokens_details": {"cached_tokens": 200},
                    "completion_tokens_details": {"reasoning_tokens": 20},
                },
            },
        )
        lines = "".join(f"data: {json.dumps(part)}\n\n" for part in parts)
        return Response(
            200,
            content=lines + "data: [DONE]\n\n",
            headers={"Content-Type": "text/event-stream"},
        )

    def totals(self) -> dict[str, str | int]:
        return {
            "requests": self.calls,
            "input_tokens": 1200 * self.completed,
            "cached_tokens": 200 * self.completed,
            "output_tokens": 300 * self.completed,
            "reasoning_tokens": 20 * self.completed,
            "usd": str(Decimal("0.0033") * self.completed),
        }


async def seed_workspace(db: Database, hasher: PasswordHasher, clock: SystemClock) -> None:
    auth = PostgresAuthStore(db)
    admin = PostgresInstanceAdmin(db)
    now = clock.now()
    password_hash = await hasher.hash_new(
        PASSWORD, username=USERNAME, email="m2-journey@example.test"
    )
    await auth.create_user(
        UserRecord(
            UUID(int=6520), USERNAME, "m2-journey@example.test", password_hash, "active", now
        )
    )
    if not (await admin.registration_policy()).has_admin:
        first = UUID(int=6521)
        await auth.create_user(
            UserRecord(
                first,
                "m2_fixture_admin",
                "m2-admin@example.test",
                password_hash,
                "active",
                now,
                is_admin=True,
            )
        )
        await admin.claim_first_admin(first)
    await PostgresInstanceProviderStore(db).upsert_model(
        CatalogModel(
            "opencode_go",
            MODEL,
            {"tools": True, "json": True},
            [
                {
                    "from": "2026-01-01T00:00:00Z",
                    "currency": "usd",
                    "input": "2",
                    "cached_input": "0.5",
                    "output": "4",
                }
            ],
            now,
        )
    )


@pytest.mark.integration
async def test_browser_m2_exit_journey(migrated_database: DatabaseUrls, tmp_path: Path) -> None:
    clock = SystemClock()
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    kdf = PasswordKdfSettings(time_cost=1, memory_cost_kib=8)
    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        await seed_workspace(
            database, PasswordHasher(load_secrets(secrets).password_pepper, kdf), clock
        )
    finally:
        await database.close()
    report = ProviderReport()
    with _loopback_socket() as listener:
        origin = f"http://localhost:{listener.getsockname()[1]}"
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                secrets_dir=secrets,
                storage_path=tmp_path,
                web_dir=WEB / "dist",
                features=frozenset({"m1", "m2"}),
                public_url=origin,
                password_kdf=kdf,
            )
        )

        @app.post("/fixture/release", include_in_schema=False)
        async def release_models() -> dict[str, bool]:
            report.release.set()
            return {"released": True}

        @app.get("/fixture/usage-report", include_in_schema=False)
        async def usage_report() -> dict[str, str | int]:
            return report.totals()

        async with AsyncClient(transport=MockTransport(report.request)) as provider:
            app.state.provider_http = provider
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    ws="websockets-sansio",
                    log_config=None,
                    access_log=False,
                    timeout_keep_alive=2,
                    timeout_graceful_shutdown=6,
                )
            )
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        if serving.done():
                            await serving
                            pytest.fail("M2 browser gateway did not start")
                        await asyncio.sleep(0.05)
                process = await asyncio.create_subprocess_exec(
                    "node",
                    "node_modules/@playwright/test/cli.js",
                    "test",
                    "--project=m2-journey",
                    "--output=test-results/m2-journey",
                    cwd=WEB,
                    env={**os.environ, "MANTLE_WEB_E2E_URL": origin},
                )
                try:
                    status = await asyncio.wait_for(process.wait(), timeout=90)
                    assert status == 0
                finally:
                    if process.returncode is None:
                        process.terminate()
                        await process.wait()
            finally:
                report.release.set()
                server.should_exit = True
                await asyncio.wait_for(serving, timeout=15)
    assert report.cancelled == {PARALLEL[2]}
    (first_chat,) = set().union(*(report.started[title] for title in (*PARALLEL, AMBIGUOUS)))
    (other_chat,) = report.started[OTHER]
    assert first_chat != other_chat
    delta = report.totals()
    print(json.dumps({"provider": "simulator", **delta}, ensure_ascii=False))
