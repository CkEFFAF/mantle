"""Exercise an isolated CLI over real TLS, with optional 80 second idle measurements."""

import asyncio
import json
import os
import platform
import socket
import ssl
import statistics
import sys
from contextlib import asynccontextmanager, suppress
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import psutil
import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from keyring.errors import NoKeyringError
from mantle_device.connection import connected_recently
from mantle_device.storage import Configuration, Enrollment
from mantle_protocol import (
    INVENTORY_CATEGORIES,
    ChallengeFrame,
    ChallengePayload,
    CloseCode,
    HelloFrame,
    InventoryFrame,
    PingFrame,
    PongFrame,
    ProofFrame,
    WelcomeFrame,
    WelcomePayload,
    encode_frame,
    proof_message,
)
from test_client import DEVICE, Issuer, _certificate, _receive
from websockets.asyncio.server import ServerConnection, serve

BUDGET = Path(__file__).resolve().parents[2] / "bench" / "budgets.json"
REPORT = "MANTLE_TEST_DEVICE_IDLE_REPORT"
SYNC = ["outbox", "jobs.v1", "files.v2"]

# On Windows a venv launcher can be the immediate subprocess. Measure the interpreter.
_CHILD = """
import os, sys
print(os.getpid(), flush=True)
if sys.stdin.buffer.read(1) != b"1":
    sys.exit(2)
from mantle_device.cli import main
result = main()
print(" ".join(name for name in ("keyring", "httpx", "sqlite3", "psutil") if name in sys.modules))
sys.exit(result)
"""


def _credentials(
    folder: Path, port: int, inventory: list[str]
) -> tuple[ssl.SSLContext, Configuration, Ed25519PrivateKey]:
    key = Ed25519PrivateKey.generate()
    listener = (
        _certificate("Idle fixture", "Idle fixture", key.public_key())
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False
        )
        .sign(key, None)
    )
    cert = folder / "fixture.pem"
    private = folder / "fixture.key"
    cert.write_bytes(listener.public_bytes(Encoding.PEM))
    private.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, private)
    config = Configuration(folder / "client")
    signer = Ed25519PrivateKey.generate()
    ca = Issuer()
    # Force the existing DPAPI / private file path. Never open the user's vault.
    with patch("keyring.set_password", side_effect=NoKeyringError()):
        ref = config.vault.store(signer)
    assert ref.backend == ("dpapi" if os.name == "nt" else "file")
    config.save(
        Enrollment(
            device_id=DEVICE,
            server=f"https://127.0.0.1:{port}",
            device_endpoint=f"wss://127.0.0.1:{port}/device/v4",
            certificate_pem=ca.pem(signer.public_key()),
            ca_pem=ca.root.public_bytes(Encoding.PEM).decode("ascii"),
            key=ref,
            tls_ca_file=cert,
            excluded=tuple(sorted(INVENTORY_CATEGORIES - set(inventory))),
        )
    )
    return tls, config, signer


@asynccontextmanager
async def _client(config: Configuration, *, command: str = _CHILD):
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "PATH",
        "TEMP",
        "TMP",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env["NO_PROXY"] = "*"
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        "-c",
        command,
        "--config-dir",
        str(config.directory),
        "device",
        "run",
        cwd=config.directory,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        assert child.stdout is not None and child.stdin is not None
        pid = int(await asyncio.wait_for(child.stdout.readline(), timeout=10))
        interpreter = psutil.Process(pid)
        assert pid == child.pid or interpreter.ppid() == child.pid
        # Never start the client before we know which process to measure.
        child.stdin.write(b"1")
        await child.stdin.drain()
        yield interpreter, child
    finally:
        if child.stdin is not None:
            child.stdin.close()
        if child.returncode is None:
            # The venv launcher can have a child even before we learn its PID.
            try:
                if sys.platform == "win32":
                    with suppress(psutil.NoSuchProcess):
                        children = psutil.Process(child.pid).children(recursive=True)
                        for descendant in reversed(children):
                            with suppress(psutil.NoSuchProcess):
                                descendant.kill()
                        _, alive = await asyncio.to_thread(psutil.wait_procs, children, timeout=5)
                        assert not alive
            finally:
                with suppress(ProcessLookupError):
                    child.kill()
                await asyncio.wait_for(child.wait(), timeout=5)


async def test_cancel_before_interpreter_reports_pid(tmp_path: Path):
    marker = tmp_path / "started"
    delayed = """import os, time
from pathlib import Path
Path("started").write_text(str(os.getpid()),encoding="ascii")
time.sleep(30)
"""

    async def run():
        async with _client(Configuration(tmp_path), command=delayed):
            pytest.fail("The child should never reach the client")

    task = asyncio.create_task(run())
    try:
        async with asyncio.timeout(7):
            while not marker.exists() or not marker.stat().st_size:
                await asyncio.sleep(0.02)
            interpreter = psutil.Process(int(marker.read_text("ascii")))
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not interpreter.is_running()


async def _handshake(
    peer: ServerConnection,
    signer: Ed25519PrivateKey,
    features: list[str],
    period: int,
    expected_certificate: bytes | None,
):
    hello = await _receive(peer)
    assert isinstance(hello, HelloFrame) and hello.p.device_id == str(DEVICE)
    assert set(SYNC) <= set(hello.p.features)
    if expected_certificate is not None:
        tls = peer.transport.get_extra_info("ssl_object")
        assert tls.getpeercert(binary_form=True) == expected_certificate
    else:
        payload = ChallengePayload(nonce=os.urandom(32), server_time=1000)
        await peer.send(encode_frame(ChallengeFrame(id=1, re=hello.id, p=payload)))
        proof = await _receive(peer)
        assert isinstance(proof, ProofFrame) and proof.re == 1
        signer.public_key().verify(proof.p.signature, proof_message(payload.nonce, DEVICE, 1000))
    welcome = WelcomePayload(version=4, features=features, heartbeat_s=period, server_time=1000)
    await peer.send(encode_frame(WelcomeFrame(id=2, re=hello.id, p=welcome)))
    report = await _receive(peer)
    assert isinstance(report, InventoryFrame)
    assert set(report.p.data) == ({"processor_memory"} if features else set())


async def _sample(peer: ServerConnection, client: psutil.Process, directory: Path, full: bool):
    def cpu_time():
        times = client.cpu_times()
        return times.user + times.system

    async def heartbeat():
        for i in range(3 if full else 1):
            ping = await _receive(peer)
            assert isinstance(ping, PingFrame)
            await peer.send(encode_frame(PongFrame(id=3 + i, re=ping.id, p=ping.p)))

    async def sample():
        if full:
            await asyncio.sleep(2)
        start = perf_counter()
        before = cpu_time()
        rss = []
        offsets = []
        for i in range(81 if full else 1):
            await asyncio.sleep(max(0, start + i - perf_counter()))
            assert connected_recently(directory)
            rss.append(client.memory_info().rss)
            offsets.append(perf_counter() - start)
        elapsed = perf_counter() - start
        used = cpu_time() - before
        return {
            "wall_seconds": elapsed,
            "cpu_seconds": used,
            "cpu_percent": 100 * used / elapsed if full else None,
            "rss_bytes": rss,
            "sample_offsets_s": offsets,
            "max_gap_s": max(b - a for a, b in zip([0, *offsets], offsets)),
            "median_bytes": int(statistics.median(rss)),
            "max_bytes": max(rss),
        }

    async with asyncio.TaskGroup() as group:
        group.create_task(heartbeat())
        metrics = group.create_task(sample())
    return metrics.result()


async def _run(folder: Path, full: bool, features: list[str], *, direct: bool = False):
    connection = asyncio.get_running_loop().create_future()

    async def handler(peer: ServerConnection):
        if not connection.done():
            connection.set_result(peer)
        await peer.wait_closed()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        inventory = ["processor_memory"] if features else []
        tls, config, signer = _credentials(folder, listener.getsockname()[1], inventory)
        expected_certificate = None
        if direct:
            enrollment = config.load()
            tls.load_verify_locations(cadata=enrollment.ca_pem)
            tls.verify_mode = ssl.CERT_REQUIRED
            expected_certificate = ssl.PEM_cert_to_DER_cert(enrollment.certificate_pem)
        async with serve(handler, sock=listener, ssl=tls, ping_interval=None, close_timeout=1):
            async with _client(config) as (process, child):
                async with asyncio.timeout(20):
                    peer = await connection
                    await _handshake(
                        peer, signer, features, 25 if full else 1, expected_certificate
                    )
                async with asyncio.timeout(95 if full else 10):
                    metrics = await _sample(peer, process, config.directory, full)
                assert (config.directory / "device.db").exists() == bool(features)
                await peer.close(int(CloseCode.CONNECTION_REPLACED))
                assert await asyncio.wait_for(child.wait(), 10) == 1
                loaded = set((await child.stdout.read()).decode().split())
                assert loaded == ({"psutil", "sqlite3"} if features else set())
                assert not connected_recently(config.directory)
                return {
                    **metrics,
                    "features": features,
                    "inventory": inventory,
                }


async def test_direct_tls_client_certificate():
    with TemporaryDirectory(prefix="mantle-mtls-") as root:
        await _run(Path(root), False, SYNC, direct=True)


async def test_device_idle():
    destination = os.environ.get(REPORT)
    enforce = os.environ.get("MANTLE_REQUIRE_DEVICE_IDLE_BUDGET") == "1"
    if enforce:
        assert destination, f"Set {REPORT} to a new report path"
    results = {}
    for name, features in (("minimal", []), ("sync", SYNC)):
        with TemporaryDirectory(prefix="mantle-idle-") as root:
            results[name] = await _run(Path(root), bool(destination), features)
    if destination:
        goals = json.loads(BUDGET.read_text("utf8"))["device_idle"]
        for row in results.values():
            row["sample_valid"] = row["max_gap_s"] <= 2
            row["within_budget"] = (
                row["max_bytes"] < goals["rss_bytes"] and row["cpu_percent"] < goals["cpu_percent"]
            )
        report = {
            "scope": "two_diagnostic_profiles_only",
            "platform": sys.platform,
            "python": platform.python_version(),
            "psutil": psutil.__version__,
            "sample_period_s": 1,
            "heartbeat_s": 25,
            "heartbeats_per_profile": 3,
            "goals": goals,
            "profiles": results,
        }
        with Path(destination).open("x", encoding="utf8") as output:
            output.write(json.dumps(report, indent=2) + "\n")
        for name, row in results.items():
            print(name, row["max_bytes"], row["cpu_percent"], row["within_budget"])
            if not row["within_budget"] and os.environ.get("GITHUB_ACTIONS") == "true":
                print(f"::warning::Device idle profile {name} exceeds the m29 release budget")
        assert all(row["sample_valid"] for row in results.values()), "sampling gap, repeat test"
        if enforce:
            assert all(row["within_budget"] for row in results.values()), "m29 device idle budget"
