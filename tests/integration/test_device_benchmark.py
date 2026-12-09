"""Run the device benchmark against a loopback gateway owned by this test."""

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path
from time import perf_counter, process_time
from uuid import UUID

import pytest
import uvicorn
from conftest import DatabaseUrls
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr
from test_device_links import _loopback_socket
from test_device_store import OWNER
from test_device_store import registry_db as registry_db
from websockets.asyncio.client import connect

from mantle.bench.http_reads import p95
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import Settings
from mantle.gateway.app import create_app
from mantle.substrate.database import Database
from sim.device import SimulatedPeer


@pytest.mark.integration
async def test_device_heartbeat_benchmark(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    scale = os.environ.get("MANTLE_TEST_DEVICE_BENCH_SCALE", "smoke")
    if scale == "reference":
        devices, interval, rounds = 1000, 25.0, 3
    elif scale == "smoke":
        devices, interval, rounds = 8, 1.0, 2
    else:
        pytest.fail("MANTLE_TEST_DEVICE_BENCH_SCALE must be smoke or reference")

    secrets = tmp_path / "secrets"
    clock = SystemClock()
    now = clock.now()
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    probe_count = 20 if scale == "reference" else 8
    seeded = [
        (UUID(int=30000 + index), Ed25519PrivateKey.generate())
        for index in range(devices + probe_count + 1)
    ]
    identities, probes = seeded[:devices], seeded[devices:]
    async with registry_db.tenant_transaction(OWNER) as conn:
        await conn.executemany(
            """
            INSERT INTO public.devices (
                id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash, excluded,
                public_key, cert_serial, cert_expires_at, enrolled_at, last_inventory_at,
                protocol_version, client_version
            )
            VALUES ($1, 'user', $2, 'Simulated device', '{}', '{}', '{}', $3, '{}',
                    $4, $5, $6, $7, $7, 4, '0.1.0-sim')
            """,
            [
                (
                    device_id,
                    OWNER.user_id,
                    b"h" * 32,
                    signer.public_key().public_bytes_raw(),
                    format(device_id.int, "x"),
                    now + timedelta(days=90),
                    now,
                )
                for device_id, signer in seeded
            ],
        )

    ready: asyncio.Queue[float] = asyncio.Queue()
    completed: asyncio.Queue[list[float]] = asyncio.Queue()
    start = asyncio.Event()
    measured = asyncio.Event()
    admissions = asyncio.Semaphore(16)
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                database_pool_min_size=min(16, devices),
                database_pool_max_size=24,
                public_url=origin,
                secrets_dir=secrets,
                features=frozenset({"m1"}),
                device_endpoint=f"wss://127.0.0.1:{port}/device/v4",
                device_auth="challenge",
            )
        )
        server = uvicorn.Server(
            uvicorn.Config(app, ws="websockets-sansio", log_config=None, access_log=False)
        )
        runner = asyncio.create_task(server.serve(sockets=[listener]))
        endpoint = f"ws://127.0.0.1:{port}/device/v4"

        async def sample(index: int, device_id: UUID, signer: Ed25519PrivateKey) -> None:
            async with admissions:
                opened = perf_counter()
                socket = await connect(endpoint, proxy=None, ping_interval=None, close_timeout=2)
                peer = SimulatedPeer(socket)
                try:
                    async with asyncio.timeout(10):
                        await peer.start(device_id, signer)
                except BaseException:
                    await socket.close()
                    raise
                await ready.put((perf_counter() - opened) * 1000)
            try:
                await start.wait()
                await asyncio.sleep(interval * index / devices)
                values = []
                for round_index in range(rounds):
                    if round_index:
                        await asyncio.sleep(interval)
                    values.append(await peer.heartbeat())
                await completed.put(values)
                await measured.wait()
            finally:
                try:
                    await peer.close()
                finally:
                    await socket.close()

        async def measure_join(device_id: UUID, signer: Ed25519PrivateKey) -> float:
            opened = perf_counter()
            async with connect(endpoint, proxy=None, ping_interval=None, close_timeout=2) as socket:
                peer = SimulatedPeer(socket)
                try:
                    async with asyncio.timeout(10):
                        await peer.start(device_id, signer)
                    return (perf_counter() - opened) * 1000
                finally:
                    await peer.close()

        try:
            async with asyncio.timeout(45 + interval * rounds):
                while not server.started or await app.state.databases.get() is None:
                    if runner.done():
                        await runner
                        pytest.fail("Device benchmark gateway stopped before startup")
                    await asyncio.sleep(0.01)
                async with asyncio.TaskGroup() as group:
                    for index, (device_id, signer) in enumerate(identities):
                        group.create_task(sample(index, device_id, signer))
                    startup = [await ready.get() for _ in identities]
                    async with registry_db.tenant_transaction(OWNER) as conn:
                        online = await conn.fetchval(
                            "SELECT count(*) FROM public.devices WHERE owner_id = $1 AND status = 'online'",
                            OWNER.user_id,
                        )
                    assert online == devices
                    await measure_join(*probes[0])
                    handshakes = [
                        await measure_join(device_id, signer) for device_id, signer in probes[1:]
                    ]
                    wall_start, cpu_start = perf_counter(), process_time()
                    start.set()
                    heartbeats = [
                        measurement for _ in identities for measurement in (await completed.get())
                    ]
                    wall, cpu = perf_counter() - wall_start, process_time() - cpu_start
                    measured.set()
                report = {
                    "scale": scale,
                    "connections": devices,
                    "interval_seconds": interval,
                    "heartbeats_expected": devices * rounds,
                    "heartbeats_received": len(heartbeats),
                    "handshake_p95_ms": p95(handshakes),
                    "fleet_startup_p95_ms": p95(startup),
                    "heartbeat_p95_ms": p95(heartbeats),
                    "combined_cpu_percent_of_four_cores": cpu / wall * 25,
                    "measurement_seconds": wall,
                }
                report_path = os.getenv("MANTLE_TEST_DEVICE_BENCH_REPORT")
                if report_path:
                    Path(report_path).write_text(
                        json.dumps(report, indent=2) + "\n", encoding="utf-8"
                    )
                assert len(heartbeats) == devices * rounds
                budgets = json.loads(
                    (Path(__file__).resolve().parents[2] / "bench" / "budgets.json").read_text(
                        encoding="utf-8"
                    )
                )["device_connections"]
                assert report["handshake_p95_ms"] < budgets["handshake_p95_ms"], report
                assert report["combined_cpu_percent_of_four_cores"] < budgets["cpu_percent"], report
        finally:
            server.should_exit = True
            await runner
