"""Library transfer probe. Run explicitly with pytest on a disposable database."""

import asyncio
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from time import perf_counter, process_time

import pytest
import uvicorn
from conftest import DatabaseUrls
from httpx2 import Client
from pydantic import SecretStr
from test_device_links import _loopback_socket
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_library import ROOT
from test_library import library_db as library_db

from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.library_protocol import PART_SIZE

PARTS = 32
SIZE = PART_SIZE * PARTS


def _send(client: Client, name: str, data: bytes, count: int, digest: str) -> str:
    body = {"scope_id": ROOT, "name": name, "size": len(data) * count, "expected_sha256": digest}
    session = client.post("/v1/uploads", json=body).raise_for_status().json()
    base = "/v1/uploads/" + session["id"]
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Part-SHA256": hashlib.sha256(data).hexdigest(),
    }
    for i in range(1, count + 1):
        result = client.put(f"{base}/parts/{i}", headers=headers, content=data)
        result.raise_for_status()
    saved = client.post(base + "/complete", json={}).raise_for_status().json()
    return "/v1/library/" + saved["id"] + "/content"


def _client() -> None:
    # Only the disposable gateway on IPv4 loopback receives the test session.
    port, login, password = json.loads(input())
    origin = f"http://127.0.0.1:{int(port)}"
    with Client(base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=90) as client:
        auth = client.post("/v1/auth/login", json={"login": login, "password": password})
        client.headers[CSRF_HEADER] = auth.raise_for_status().json()["csrf_token"]
        client.headers["Cookie"] = f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}"
        warmup = _send(client, "warmup.bin", b"x", 1, hashlib.sha256(b"x").hexdigest())
        if client.get(warmup).raise_for_status().content != b"x":
            raise ValueError("Unexpected warmup content")

        part = os.urandom(PART_SIZE)
        full = hashlib.sha256()
        for _ in range(PARTS):
            full.update(part)
        print("ready", flush=True)
        input()
        path = _send(client, "probe.bin", part, PARTS, full.hexdigest())
        print("upload", flush=True)
        input()
        copied = hashlib.sha256()
        with client.stream("GET", path) as response:
            response.raise_for_status()
            for block in response.iter_bytes(1024 * 1024):
                copied.update(block)
        if copied.digest() != full.digest():
            raise ValueError("Transfer checksum mismatch")
        print("download", flush=True)


async def _measure(port: int, login: str, password: str) -> dict[str, object]:
    # CPU time of the gateway process includes its thread pool but excludes the client and DB.
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        str(Path(__file__).resolve()),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        # The script imports the test helpers, which need the repository root (`sim`).
        env={k: v for k, v in os.environ.items() if not k.startswith("MANTLE_")}
        | {"PYTHONPATH": str(Path(__file__).resolve().parents[2])},
    )
    report: dict[str, object] = {
        "event_loop": type(asyncio.get_running_loop()).__module__,
        "bytes_each_way": SIZE,
    }
    budgets = Path(__file__).resolve().parents[2] / "bench" / "budgets.json"
    goal = json.loads(budgets.read_text(encoding="utf-8"))["library"][
        "transfer_cpu_percent_at_100_MBps"
    ]
    try:
        assert child.stdin is not None and child.stdout is not None
        child.stdin.write(json.dumps([port, login, password]).encode() + b"\n")
        ready = await child.stdout.readline()
        assert ready.strip() == b"ready"
        for phase in ("upload", "download"):
            wall_start, cpu_start = perf_counter(), process_time()
            child.stdin.write(b"\n")
            status = await child.stdout.readline()
            wall, cpu = perf_counter() - wall_start, process_time() - cpu_start
            assert status.strip() == phase.encode()
            normalized = 100 * cpu / (4 * (SIZE / 100_000_000))
            report[phase] = {
                "wall_seconds": wall,
                "gateway_cpu_seconds": cpu,
                "MBps": SIZE / 1_000_000 / wall,
                "cpu_percent_of_four_cores": cpu / wall * 25,
                "estimated_cpu_percent_at_100_MBps": normalized,
                "below_cpu_budget": normalized < goal,
            }
        result = await child.wait()
        assert result == 0
        return report
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


@pytest.mark.integration
async def test_transfer(
    library_db: Database, migrated_database: DatabaseUrls, tmp_path: Path
) -> None:
    keys = tmp_path / "keys"
    init_secrets(keys)
    init_device_ca(keys, SystemClock())
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                secrets_dir=keys,
                storage_path=tmp_path / "storage",
                public_url=f"http://127.0.0.1:{port}",
                features=frozenset({"m1", "m2", "m4"}),
                password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            )
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                log_config=None,
                access_log=False,
                proxy_headers=False,
                ws="websockets-sansio",
                ws_per_message_deflate=False,
                timeout_graceful_shutdown=5,
            )
        )
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if serving.done():
                        await serving
                        pytest.fail("Transfer gateway did not start")
                    await asyncio.sleep(0.05)
            auth = PostgresAuthStore(library_db)
            user = await auth.user_by_id(OWNER)
            assert user is not None
            password = secrets.token_hex(18)
            hashed = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.update_user(OWNER, {"password_hash": hashed})
            async with asyncio.timeout(150):
                report = await _measure(port, user.username, password)
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, timeout=15)
    print("Library transfer:", json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    _client()
