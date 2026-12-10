"""Measure sustained workspace events through PostgreSQL and real loopback WebSockets."""

import asyncio
import json
import os
import sys
from pathlib import Path
from time import perf_counter, perf_counter_ns, thread_time
from typing import TypedDict
from uuid import UUID

import pytest
import uvicorn
from conftest import DatabaseUrls
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_device_links import _loopback_socket
from websockets.asyncio.client import ClientConnection, connect
from websockets.typing import Origin

from mantle.auth.sessions import SESSION_COOKIE
from mantle.bench.http_reads import p95
from mantle.core.clock import SystemClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.realtime import MAX_CONNECTIONS_PER_USER
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.auth_protocol import UserRecord
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner

ROOT = Path(__file__).resolve().parents[2]
WRITERS = 8
SECONDS = 30
MEMORY_ID_START = 70_000
CLIENT_PROCESSES = 4
PASSWORD = "synthetic garden breeze and twilight"


async def _sessions(
    app: FastAPI, database: Database, origin: str, users: tuple[UUID, ...], clock: SystemClock
) -> list[str]:
    auth = PostgresAuthStore(database)
    cookies = []
    for index, user_id in enumerate(users):
        name = f"event_bench_{index}"
        email = f"{name}@example.test"
        digest = await app.state.password_hasher.hash_new(PASSWORD, username=name, email=email)
        await auth.create_user(UserRecord(user_id, name, email, digest, "active", clock.now()))
        transport = ASGITransport(app=app, client=(f"192.0.2.{index + 1}", 12345))
        async with AsyncClient(base_url=origin, transport=transport) as http:
            reply = await http.post("/v1/auth/login", json={"login": name, "password": PASSWORD})
            assert reply.status_code == 200
            cookie = next(
                entry.split(";", 1)[0]
                for entry in reply.headers.get_list("set-cookie")
                if entry.startswith(f"{SESSION_COOKIE}=")
            )
            cookies.append(cookie)
    return cookies


class Shard(TypedDict):
    origin: str
    tenants: int
    event_count: int
    connections: list[tuple[int, str, str]]


async def _client_shard(shard: Shard) -> list[float]:
    endpoint = shard["origin"].replace("http://localhost:", "ws://127.0.0.1:") + "/v1/ws"
    opened: list[ClientConnection] = []
    gate = asyncio.Semaphore(12)

    async def subscribe(cookie: str) -> ClientConnection:
        async with gate:
            socket = await connect(
                endpoint,
                origin=Origin(shard["origin"]),
                additional_headers={"Cookie": cookie},
                proxy=None,
                ping_interval=None,
                close_timeout=2,
            )
            opened.append(socket)
            await socket.send(json.dumps({"op": "subscribe", "channels": [{"name": "user"}]}))
            ack = json.loads(await socket.recv())
            assert (ack["op"], ack["ch"]) == ("subscribed", "user")
            return socket

    async def receive(socket: ClientConnection, index: int, owner: str) -> list[float]:
        expected = set(range(index, shard["event_count"], shard["tenants"]))
        latencies = []
        while expected:
            frame = json.loads(await socket.recv())
            assert frame.get("op") not in ("resync", "revoked")
            if frame.get("type") != "memory.created":
                continue
            data = frame["data"]
            marker = UUID(data["payload"]["memory_id"]).int
            sequence = (marker & 0xFFFFFFFF) - MEMORY_ID_START
            sent_at = marker >> 32
            assert data["owner_id"] == owner
            assert sequence in expected, "Duplicate or unexpected event"
            expected.remove(sequence)
            latencies.append((perf_counter_ns() - sent_at) / 1_000_000)
        return latencies

    try:
        async with asyncio.TaskGroup() as connecting:
            sockets = [
                connecting.create_task(subscribe(cookie)) for _, _, cookie in shard["connections"]
            ]
        print("ready", flush=True)
        async with asyncio.TaskGroup() as activity:
            readers = [
                activity.create_task(receive(sock.result(), index, owner))
                for sock, (index, owner, _) in zip(sockets, shard["connections"], strict=True)
            ]
    finally:
        await asyncio.gather(*(socket.close() for socket in opened), return_exceptions=True)
    return [sample for reader in readers for sample in reader.result()]


async def _measure(
    origin: str,
    database: Database,
    users: tuple[UUID, ...],
    cookies: list[str],
    connections: int,
    rate: int,
    clock: SystemClock,
) -> dict[str, float | int]:
    events = PostgresEventLog(database, clock)
    event_count = rate * SECONDS
    clients: list[asyncio.subprocess.Process] = []
    schedule_lag: list[float] = []
    append_times: list[float] = []
    start = 0.0
    accounts = [
        (index, str(owner), cookie)
        for index, (owner, cookie) in enumerate(zip(users, cookies, strict=True))
    ]
    assigned = [accounts[index % len(accounts)] for index in range(connections)]

    async def prepare(offset: int) -> asyncio.StreamReader:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).resolve()),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        clients.append(process)
        assert process.stdin is not None and process.stdout is not None
        shard = Shard(
            origin=origin,
            tenants=len(users),
            event_count=event_count,
            connections=assigned[offset::CLIENT_PROCESSES],
        )
        process.stdin.write(json.dumps(shard).encode("utf-8"))
        await process.stdin.drain()
        process.stdin.close()
        if (await process.stdout.readline()).strip() != b"ready":
            pytest.fail("Workspace event client did not subscribe")
        return process.stdout

    async def write(offset: int) -> None:
        for index in range(offset, event_count, WRITERS):
            scheduled = start + index / rate
            wait = scheduled - perf_counter()
            if wait > 0:
                await asyncio.sleep(wait)
            owner = users[index % len(users)]
            ctx = TenantContext(owner)
            emitted = perf_counter_ns()
            schedule_lag.append(max(0.0, (emitted / 1_000_000_000 - scheduled) * 1000))
            marker = UUID(int=(emitted << 32) | (MEMORY_ID_START + index))
            draft = EventDraft(
                Owner.user(owner),
                EventActor("user", owner),
                "memory.created",
                {"memory_id": str(marker), "kind": "fact"},
            )
            await events.append(ctx, draft)
            append_times.append((perf_counter_ns() - emitted) / 1_000_000)

    try:
        async with asyncio.timeout(60), asyncio.TaskGroup() as opening:
            shards = [opening.create_task(prepare(index)) for index in range(CLIENT_PROCESSES)]
        async with asyncio.timeout(SECONDS + 45), asyncio.TaskGroup() as activity:
            readers = [activity.create_task(shard.result().read()) for shard in shards]
            cpu_start = thread_time()
            start = perf_counter()
            writers = [activity.create_task(write(index)) for index in range(WRITERS)]
            await asyncio.gather(*writers)
            elapsed = perf_counter() - start
            cpu_elapsed = thread_time() - cpu_start
        for process in clients:
            status = await process.wait()
            assert status == 0
    finally:
        for process in clients:
            if process.returncode is None:
                process.terminate()
                await process.wait()

    latencies = [sample for reader in readers for sample in json.loads(reader.result())]
    expected_frames = sum(
        len(range(index % len(users), event_count, len(users))) for index in range(connections)
    )
    assert len(latencies) == expected_frames
    return {
        "connections": connections,
        "client_processes": CLIENT_PROCESSES,
        "tenants": len(users),
        "writers": WRITERS,
        "committed_events": event_count,
        "delivered_frames": len(latencies),
        "offered_events_per_second": rate,
        "seconds": round(elapsed, 2),
        "gateway_cpu_seconds": round(cpu_elapsed, 2),
        "events_per_second": round(event_count / elapsed, 2),
        "write_schedule_lag_p95_ms": round(p95(schedule_lag), 2),
        "append_p95_ms": round(p95(append_times), 2),
        "delivery_p95_ms": round(p95(latencies), 2),
    }


@pytest.mark.integration
async def test_workspace_event_delivery_load(
    migrated_database: DatabaseUrls, tmp_path: Path
) -> None:
    budget = json.loads((ROOT / "bench/budgets.json").read_text("utf-8"))["workspace_events"]
    connections = int(budget["connections"])
    tenants = (connections + MAX_CONNECTIONS_PER_USER - 1) // MAX_CONNECTIONS_PER_USER
    users = tuple(UUID(int=6900 + index) for index in range(tenants))
    clock = SystemClock()
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    database = await Database.open(migrated_database.app, min_size=WRITERS, max_size=WRITERS)
    try:
        with _loopback_socket() as listener:
            origin = f"http://localhost:{listener.getsockname()[1]}"
            app = create_app(
                Settings(
                    database_url=SecretStr(migrated_database.app),
                    database_pool_max_size=24,
                    secrets_dir=secrets,
                    features=frozenset({"m1", "m2"}),
                    public_url=origin,
                    password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
                )
            )
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    ws="websockets-sansio",
                    backlog=256,
                    log_config=None,
                    access_log=False,
                    timeout_graceful_shutdown=5,
                    ws_per_message_deflate=False,
                )
            )
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        if serving.done():
                            await serving
                            pytest.fail("Event benchmark gateway did not start")
                        await asyncio.sleep(0.05)
                cookies = await _sessions(app, database, origin, users, clock)
                report = await _measure(
                    origin,
                    database,
                    users,
                    cookies,
                    connections,
                    int(budget["events_per_second"] * 1.1),
                    clock,
                )
            finally:
                server.should_exit = True
                await asyncio.wait_for(serving, timeout=15)
    finally:
        await database.close()

    evidence = (
        json.dumps({"event_loop": type(asyncio.get_running_loop()).__module__, **report}, indent=2)
        + "\n"
    )
    print(evidence, end="")
    report_path = os.environ.get("MANTLE_TEST_WORKSPACE_EVENT_REPORT")
    if report_path:
        Path(report_path).write_text(evidence, encoding="utf-8")
    assert report["events_per_second"] >= budget["events_per_second"]
    assert report["delivery_p95_ms"] < budget["delivery_p95_ms"]


if __name__ == "__main__":
    with asyncio.Runner() as runner:
        measured = runner.run(_client_shard(json.load(sys.stdin)))
    print(json.dumps(measured), flush=True)
