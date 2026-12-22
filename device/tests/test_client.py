import ast
import asyncio
import json
import os
import socket
import ssl
import subprocess
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import httpx
import keyring
import psutil
import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from keyring.errors import NoKeyringError
from mantle_device import inventory
from mantle_device.cli import main
from mantle_device.connection import _ConnectionOperations, connected_recently, run_device
from mantle_device.enrollment import enroll
from mantle_device.errors import DeviceError
from mantle_device.storage import Configuration, Enrollment
from mantle_protocol import (
    ChallengeFrame,
    ChallengePayload,
    EmptyPayload,
    Frame,
    HelloFrame,
    InventoryFrame,
    PingFrame,
    PongFrame,
    ProofFrame,
    RenewCSRFrame,
    RenewedFrame,
    RenewedPayload,
    RenewFrame,
    TimestampPayload,
    WelcomeFrame,
    WelcomePayload,
    decode_frame,
    encode_frame,
    inventory_digest,
    proof_message,
)
from websockets.asyncio.server import ServerConnection, serve

DEVICE = UUID(int=1601)


def _name(value: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])


def _certificate(subject: str, issuer: str, key: Ed25519PublicKey) -> x509.CertificateBuilder:
    now = datetime.now(UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(_name(subject))
        .issuer_name(_name(issuer))
        .public_key(key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=1))
    )


class Issuer:
    def __init__(self) -> None:
        self.key = Ed25519PrivateKey.generate()
        self.name = "Mantle fixture CA"
        self.root = (
            _certificate(self.name, self.name, self.key.public_key())
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(self.key, None)
        )

    def pem(self, key: Ed25519PublicKey) -> str:
        return (
            _certificate(str(DEVICE), self.name, key)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=True)
            .sign(self.key, None)
            .public_bytes(Encoding.PEM)
            .decode("ascii")
        )


@pytest.fixture
def memory_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    entries: dict[str, str] = {}
    monkeypatch.setattr(
        keyring, "set_password", lambda service, label, value: entries.__setitem__(label, value)
    )
    monkeypatch.setattr(keyring, "get_password", lambda service, label: entries.get(label))
    monkeypatch.setattr(keyring, "delete_password", lambda service, label: entries.pop(label))
    return entries


def test_client_has_no_import_dependency_on_the_server() -> None:
    source = Path(__file__).resolve().parents[1] / "src"
    for file in source.rglob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module.split(".")[0] != "mantle"
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "mantle" for alias in node.names)


def test_local_protected_file_is_used_if_system_keyring_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(*args: object) -> None:
        raise NoKeyringError

    monkeypatch.setattr(keyring, "set_password", unavailable)
    client = Configuration(tmp_path / "device")
    key = Ed25519PrivateKey.generate()
    stored = client.vault.store(key)
    path = client.directory / f"{stored.id}.key"
    assert client.vault.load(stored).private_bytes_raw() == key.private_bytes_raw()
    if os.name == "nt":
        assert stored.backend == "dpapi" and key.private_bytes_raw() not in path.read_bytes()
    else:
        assert stored.backend == "file" and path.stat().st_mode & 0o077 == 0
    client.vault.delete(stored)
    assert not path.exists()


def test_keyring_read_fails_closed_without_switching_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: dict[str, str]
) -> None:
    vault = Configuration(tmp_path).vault
    key = Ed25519PrivateKey.generate()
    ref = vault.store(key)
    assert ref.backend == "keyring"
    assert vault.load(ref).public_key() == key.public_key()
    memory_keyring.clear()
    with pytest.raises(DeviceError, match="missing from the system key store"):
        vault.load(ref)

    def unavailable(*args: object) -> None:
        raise NoKeyringError("private backend diagnostic")

    monkeypatch.setattr(keyring, "get_password", unavailable)
    with pytest.raises(DeviceError, match="^The device key could not be opened$"):
        vault.load(ref)
    assert not list(tmp_path.iterdir())


def test_inventory_tolerates_only_expected_probe_errors(monkeypatch: pytest.MonkeyPatch):
    def fail() -> None:
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "net_if_addrs", fail)
    skip = inventory.INVENTORY_CATEGORIES - {"network"}
    assert inventory.collect_inventory(skip) == {"network": {}}

    def broken() -> None:
        raise RuntimeError("probe bug")

    monkeypatch.setattr(psutil, "net_if_addrs", broken)
    with pytest.raises(RuntimeError, match="probe bug"):
        inventory.collect_inventory(skip)


def test_windows_processor_inventory_runs_the_platform_lookup_in_a_short_probe(monkeypatch):
    monkeypatch.setattr(
        inventory, "sys", SimpleNamespace(platform="win32", executable="fixture-python.exe")
    )

    def probe(argv, **options):
        assert argv[:3] == ["fixture-python.exe", "-I", "-S"]
        assert "platform.processor()" in argv[-2] and "psutil.virtual_memory()" in argv[-2]
        assert options["timeout"] > 0 and options["check"]
        return subprocess.CompletedProcess(argv, 0, '["Fixture processor", 8192]\r\n', "")

    monkeypatch.setattr(inventory.subprocess, "run", probe)
    monkeypatch.setattr(
        inventory.platform, "processor", lambda: pytest.fail("WMI loaded in client")
    )
    monkeypatch.setattr(psutil, "virtual_memory", lambda: pytest.fail("Memory probe ran in client"))
    skip = inventory.INVENTORY_CATEGORIES - {"processor_memory"}
    snapshot = inventory.collect_inventory(skip)["processor_memory"]
    assert snapshot["model"] == "Fixture processor" and snapshot["ram_bytes"] == 8192


def test_windows_processor_inventory_falls_back_if_the_probe_cannot_run(monkeypatch):
    monkeypatch.setattr(
        inventory, "sys", SimpleNamespace(platform="win32", executable="fixture-python.exe")
    )

    def unavailable(*args, **options):
        raise OSError

    monkeypatch.setattr(inventory.subprocess, "run", unavailable)
    monkeypatch.setattr(inventory, "_linux_cpu", lambda: "")
    monkeypatch.setattr(inventory.platform, "processor", lambda: "")
    monkeypatch.setattr(inventory.platform, "machine", lambda: "fixture-arch")
    assert inventory._processor()["model"] == "fixture-arch"


def test_linux_processor_inventory_names_the_model(tmp_path):
    info = tmp_path / "cpuinfo"
    info.write_text("processor\t: 0\nmodel name\t: Fixture  CPU 9\nprocessor\t: 1\n")
    assert inventory._linux_cpu(info) == "Fixture CPU 9"
    assert inventory._linux_cpu(tmp_path / "missing") == ""


async def test_idle_sessions_only_load_operations_after_first_invocation(tmp_path):
    operations = _ConnectionOperations(tmp_path, 14231)
    advertised = operations.features()
    assert {"jobs.v1", "files.v2", "outbox", "relay.v1"} <= set(advertised)
    operations.close_transfers(reconnect=True)
    await operations.sockets.close()
    await operations.relays.close()
    assert operations._operations is None

    async def emit(level: str, text: str) -> None:
        pytest.fail(f"Unexpected {level} output from system.info")

    info = await operations.run("system.info", {}, emit, None)
    assert info["file_service"] == "files.v2"
    active = operations._operations
    assert active is not None and active.relays.upstream == 14231
    assert operations.features() == advertised == active.features()
    await operations.run("system.info", {}, emit, None)
    assert operations._operations is active


@pytest.mark.parametrize(
    ("system", "executable", "output", "vendor"),
    [
        ("Linux", "lspci", "00:01.0 VGA compatible controller: AMD Radeon fixture", "AMD"),
        ("Darwin", "system_profiler", " Chipset Model: Apple fixture GPU", "Apple"),
        ("Windows", "powershell.exe", "AMD Radeon fixture", "AMD"),
    ],
)
def test_inventory_gpu_sources_and_exclusions(
    system: str, executable: str, output: str, vendor: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inventory.platform, "system", lambda: system)
    calls = []

    def run(command: str, *args: str) -> str:
        calls.append(command)
        return output if command == executable else ""

    monkeypatch.setattr(inventory, "_run", run)
    skip = inventory.INVENTORY_CATEGORIES - {"accelerators"}
    assert inventory.collect_inventory(skip)["accelerators"]["gpus"][0]["vendor"] == vendor
    calls.clear()
    assert inventory.collect_inventory(inventory.INVENTORY_CATEGORIES) == {}
    assert calls == []


async def test_enrollment_reuses_idempotency_key_on_transport_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: dict[str, str]
) -> None:
    issuer = Issuer()
    attempts = []

    async def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        attempts.append((request.headers["idempotency-key"], body))
        if len(attempts) == 1:
            raise httpx.ReadError("fixture transient condition")
        public = x509.load_pem_x509_csr(body["csr"].encode("ascii")).public_key()
        assert isinstance(public, Ed25519PublicKey)
        return httpx.Response(
            201,
            json={
                "device_id": str(DEVICE),
                "certificate_pem": issuer.pem(public),
                "ca_pem": issuer.root.public_bytes(Encoding.PEM).decode("ascii"),
                "device_endpoint": "wss://mantle.example.test:8443/device/v4",
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    config = Configuration(tmp_path / "device")
    enrolled = await enroll(
        config,
        "https://mantle.example.test",
        "synthetic-enrollment-placeholder",
        name="Lab",
        inventory={},
        excluded=("network",),
        tls_ca=None,
    )
    assert attempts[0] == attempts[1]
    assert enrolled.device_id == DEVICE and config.load() == enrolled
    assert "synthetic-enrollment-placeholder" not in config.path.read_text(encoding="utf-8")
    assert len(memory_keyring) == 1
    assert main(["--config-dir", str(config.directory), "device", "forget"]) == 0
    assert not memory_keyring and not config.path.exists()


async def _receive(peer: ServerConnection) -> Frame:
    raw = await peer.recv()
    assert isinstance(raw, bytes)
    return decode_frame(raw)


async def test_device_run_proves_identity_and_activates_renewal(
    tmp_path: Path, memory_keyring: dict[str, str]
) -> None:
    fixture_ca = Issuer()
    key = Ed25519PrivateKey.generate()
    server_key = Ed25519PrivateKey.generate()
    server_cert = (
        _certificate("Local TLS fixture", "Local TLS fixture", server_key.public_key())
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False
        )
        .sign(server_key, None)
    )
    cert = tmp_path / "listener.pem"
    cert.write_bytes(server_cert.public_bytes(Encoding.PEM))
    private = tmp_path / "listener-key.pem"
    private.write_bytes(server_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, private)
    config = Configuration(tmp_path / "device")
    reference = config.vault.store(key)
    completed = asyncio.Event()
    accepted: list[Ed25519PublicKey] = [key.public_key()]
    snapshot = {"system": {"family": "fixture"}}

    async def handler(peer: ServerConnection) -> None:
        hello = await _receive(peer)
        assert isinstance(hello, HelloFrame) and hello.p.device_id == str(DEVICE)
        payload = ChallengePayload(nonce=b"x" * 32, server_time=1000)
        await peer.send(encode_frame(ChallengeFrame(id=1, re=hello.id, p=payload)))
        proof = await _receive(peer)
        assert isinstance(proof, ProofFrame) and proof.re == 1
        accepted[-1].verify(proof.p.signature, proof_message(payload.nonce, DEVICE, 1000))
        await peer.send(
            encode_frame(
                WelcomeFrame(
                    id=2,
                    re=hello.id,
                    p=WelcomePayload(version=4, features=[], heartbeat_s=2, server_time=1000),
                )
            )
        )
        report = await _receive(peer)
        assert isinstance(report, InventoryFrame)
        assert report.p.hash == inventory_digest(snapshot, ("network",)).hex()
        await peer.send(encode_frame(PingFrame(id=3, p=TimestampPayload(ts=1))))
        pong = await _receive(peer)
        assert isinstance(pong, PongFrame) and pong.re == 3
        if len(accepted) == 1:
            await peer.send(encode_frame(RenewFrame(id=4, p=EmptyPayload())))
            renewal = await _receive(peer)
            assert isinstance(renewal, RenewCSRFrame) and renewal.re == 4
            new = x509.load_pem_x509_csr(renewal.p.csr.encode("ascii")).public_key()
            assert isinstance(new, Ed25519PublicKey)
            accepted.append(new)
            await peer.send(
                encode_frame(
                    RenewedFrame(
                        id=5,
                        re=renewal.id,
                        p=RenewedPayload(certificate_pem=fixture_ca.pem(new)),
                    )
                )
            )
        else:
            completed.set()
        await peer.wait_closed()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config.save(
            Enrollment(
                device_id=DEVICE,
                server="http://127.0.0.1:8000",
                device_endpoint=f"wss://127.0.0.1:{port}/device/v4",
                certificate_pem=fixture_ca.pem(key.public_key()),
                ca_pem=fixture_ca.root.public_bytes(Encoding.PEM).decode("ascii"),
                key=reference,
                tls_ca_file=cert,
                excluded=("network",),
            )
        )
        async with serve(handler, sock=listener, ssl=tls, close_timeout=1):
            runner = asyncio.create_task(run_device(config, collect=lambda _: snapshot))
            try:
                async with asyncio.timeout(12):
                    await completed.wait()
                assert connected_recently(config.directory)
                refreshed = config.load()
                assert refreshed.previous is None and refreshed.key != reference
                assert set(memory_keyring) == {refreshed.key.id}
            finally:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner
    assert not connected_recently(config.directory)


async def test_first_enrollment_over_loopback_keeps_the_gateway_tls_identity(
    tmp_path: Path, memory_keyring: dict[str, str]
):
    from mantle_device.errors import DeviceError

    issuer = Issuer()
    name = "mantle.example.test"
    server_key = Ed25519PrivateKey.generate()
    server_cert = (
        _certificate(name, name, server_key.public_key())
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), False)
        .sign(server_key, None)
    )
    ca = tmp_path / "endpoint.pem"
    ca.write_bytes(server_cert.public_bytes(Encoding.PEM))
    private = tmp_path / "endpoint-key.pem"
    private.write_bytes(server_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(ca, private)
    names = []
    context.set_servername_callback(lambda sock, host, ctx: names.append(host))
    requests = []
    via = UUID(int=505)

    async def reply(reader, writer):
        headers = (await reader.readuntil(b"\r\n\r\n")).decode("ascii")
        fields = dict(line.split(": ", 1) for line in headers.split("\r\n")[1:] if line)
        body = json.loads(await reader.readexactly(int(fields["Content-Length"])))
        requests.append((headers, fields["Host"], body["via"]))
        public = x509.load_pem_x509_csr(body["csr"].encode()).public_key()
        data = json.dumps(
            {
                "device_id": str(DEVICE),
                "certificate_pem": issuer.pem(public),
                "ca_pem": issuer.root.public_bytes(Encoding.PEM).decode(),
                "device_endpoint": "wss://mantle.example.test:8443/device/v4",
            }
        ).encode()
        writer.write(
            f"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
            + data
        )
        await writer.drain()
        writer.close()

    config = Configuration(tmp_path / "target")
    async with await asyncio.start_server(reply, "127.0.0.1", 0, ssl=context) as server:
        port = server.sockets[0].getsockname()[1]

        async def join(origin, local_port):
            return await enroll(
                config,
                origin,
                "synthetic-relay-test",
                name="GPU",
                inventory={},
                excluded=(),
                tls_ca=ca,
                via=via,
                via_port=local_port,
            )

        for origin, local in [
            ("http://localhost", port),
            ("https://wrong.example.test", port),
            ("https://" + name, 443),
            ("https://" + name, None),
        ]:
            with pytest.raises(DeviceError):
                await join(origin, local)
        assert not requests and not memory_keyring and not config.path.exists()
        origin = "https://" + name + ":9443"
        issued = await join(origin, port)
    assert len(requests) == 1
    headers, host, jump = requests[0]
    assert headers.startswith("POST /v1/devices/enroll HTTP/1.1")
    assert host == name + ":9443" and jump == str(via) and names[-1] == name
    assert issued.server == origin and issued.device_id == DEVICE and config.load() == issued
    assert len(memory_keyring) == 1 and "synthetic-relay-test" not in config.path.read_text("utf8")


def test_relay_cli_prompts_without_echo_and_fails_closed_without_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import getpass
    from unittest.mock import AsyncMock, Mock

    join = AsyncMock(return_value=Mock(device_id=DEVICE))
    monkeypatch.setattr("mantle_device.cli.enroll", join)
    monkeypatch.setattr("mantle_device.cli.collect_inventory", lambda excluded: {})
    read = Mock(side_effect=[getpass.GetPassWarning("no private tty"), "synthetic-relay-test"])
    monkeypatch.setattr(getpass, "getpass", read)
    args = [
        "--config-dir",
        str(tmp_path / "config"),
        "device",
        "enroll",
        "--server",
        "https://gw.example.test",
        "--via",
        str(DEVICE),
        "--via-port",
        "15443",
        "--yes",
    ]
    assert main(args[:-3]) == 1 and read.call_count == 0
    assert main(args) == 1 and not join.called
    assert main(args) == 0 and join.await_args.kwargs["via"] == DEVICE
    stdout, stderr = capsys.readouterr()
    assert "synthetic-relay-test" not in stdout + stderr
