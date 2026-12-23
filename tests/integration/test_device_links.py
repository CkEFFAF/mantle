"""Exercise both device transports using local sockets and a disposable registry."""

import asyncio
import ipaddress
import socket
import ssl
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid5

import pytest
import uvicorn
from conftest import DatabaseUrls
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import NameOID
from mantle_protocol import (
    ChallengeFrame,
    ErrorFrame,
    Frame,
    HelloFrame,
    HelloPayload,
    InventoryFrame,
    InventoryPayload,
    InvokeFrame,
    OutboxAckFrame,
    OutboxBatch,
    OutboxBatchFrame,
    OutboxItem,
    PingFrame,
    PongFrame,
    ProofFrame,
    ProofPayload,
    RenewCSRFrame,
    RenewCSRPayload,
    RenewedFrame,
    RenewFrame,
    ResultFrame,
    ResultPayload,
    RevokedFrame,
    TimestampPayload,
    WelcomeFrame,
    decode_frame,
    encode_frame,
    inventory_digest,
    proof_message,
)
from pydantic import SecretStr
from test_device_store import DEVICE, OWNER
from test_device_store import registry_db as registry_db
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidMessage

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca, load_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import Settings
from mantle.fabric.connector_catalog import discover_tools
from mantle.fabric.connector_stdio import DeviceConnectors
from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.app import create_app
from mantle.substrate.connectors_protocol import DeviceStdio
from mantle.substrate.database import Database
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.devices_protocol import EnrollmentCandidate, EnrollmentHints, EnrollmentToken
from mantle.substrate.events import PostgresEventLog
from sim.connector import TOOL


def _loopback_socket() -> socket.socket:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    return listener


def _key_file(path: Path, key: Ed25519PrivateKey) -> Path:
    path.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    return path


def _server_certificate(directory: Path, clock: FakeClock) -> tuple[Path, Path]:
    key = Ed25519PrivateKey.generate()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mantle loopback fixture")])
    leaf = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(clock.now() - timedelta(hours=1))
        .not_valid_after(clock.now() + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, None)
    )
    cert = directory / "gateway.pem"
    cert.write_bytes(leaf.public_bytes(Encoding.PEM))
    return cert, _key_file(directory / "gateway-key.pem", key)


async def _seed(
    db: Database,
    secrets: Path,
    clock: FakeClock,
    *,
    certificate_age: timedelta = timedelta(),
    device_id: UUID = DEVICE,
) -> tuple[PostgresDeviceRegistry, Ed25519PrivateKey, bytes]:
    init_secrets(secrets)
    signing_clock = FakeClock(clock.now() - certificate_age)
    init_device_ca(secrets, signing_clock)
    authority = load_device_ca(secrets, signing_clock)
    store = PostgresDeviceRegistry(db, PostgresEventLog(db, clock))
    now = clock.now()
    token = EnrollmentToken(
        uuid5(device_id, "enrollment"),
        OWNER.user_id,
        EnrollmentHints(),
        now + timedelta(minutes=15),
    )
    digest = device_id.bytes * 2
    await store.create_enrollment(OWNER, token, digest, now)
    key = Ed25519PrivateKey.generate()
    req = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)

    def build(claim: EnrollmentToken) -> EnrollmentCandidate:
        return EnrollmentCandidate(
            authority.issue(
                device_id,
                claim.owner_id,
                key.public_key().public_bytes_raw(),
                req.public_bytes(Encoding.PEM),
            ),
            {},
            b"x" * 32,
            (),
            4,
            "0.1.0",
        )

    enrollment = await store.enroll(digest, now, build)
    assert enrollment is not None
    return store, key, enrollment.certificate_pem


async def _hello(
    peer: ClientConnection, device_id: UUID = DEVICE, *, features: list[str] | None = None
) -> None:
    await peer.send(
        encode_frame(
            HelloFrame(
                id=1,
                p=HelloPayload(
                    versions=[4],
                    features=features or [],
                    client_version="0.1.0",
                    device_id=str(device_id),
                ),
            )
        )
    )


async def _frame(peer: ClientConnection) -> Frame:
    raw = await peer.recv()
    assert isinstance(raw, bytes)
    return decode_frame(raw)


@pytest.mark.integration
async def test_standalone_tls_requires_registered_client_certificate_and_replaces_old_link(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    store, device_key, device_pem = await _seed(
        registry_db, secrets, clock, certificate_age=timedelta(days=61)
    )
    cert, key = _server_certificate(tmp_path, clock)
    with _loopback_socket() as reservation:
        port = reservation.getsockname()[1]
    endpoint = f"wss://127.0.0.1:{port}/device/v4"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            secrets_dir=secrets,
            features=frozenset({"m1"}),
            public_url="http://127.0.0.1:8000",
            device_endpoint=endpoint,
            device_port=port,
            device_tls_cert=cert,
            device_tls_key=key,
        )
    )
    app.state.device_clock = clock
    no_device_cert = ssl.create_default_context(cafile=cert)
    device_context = ssl.create_default_context(cafile=cert)
    device_cert = tmp_path / "device.pem"
    device_cert.write_bytes(device_pem)
    device_context.load_cert_chain(device_cert, _key_file(tmp_path / "device-key.pem", device_key))
    async with app.router.lifespan_context(app), asyncio.timeout(15):
        while await app.state.databases.get() is None:
            await asyncio.sleep(0.01)
        with pytest.raises((InvalidMessage, OSError)):
            async with connect(endpoint, ssl=no_device_cert, proxy=None):
                pytest.fail("mTLS accepted a client without a certificate")

        async with connect(endpoint, ssl=device_context, proxy=None) as wrong_device:
            await _hello(wrong_device, UUID(int=1499))
            with pytest.raises(ConnectionClosed) as refused:
                await wrong_device.recv()
            assert refused.value.rcvd is not None and refused.value.rcvd.code == 4401

        async with connect(endpoint, ssl=device_context, proxy=None) as first:
            await _hello(first)
            welcome = await _frame(first)
            assert isinstance(welcome, WelcomeFrame) and welcome.p.heartbeat_s == 25
            renewal = await _frame(first)
            assert isinstance(renewal, RenewFrame)
            next_key = Ed25519PrivateKey.generate()
            next_request = (
                x509.CertificateSigningRequestBuilder()
                .subject_name(x509.Name([]))
                .sign(next_key, None)
            )
            await first.send(
                encode_frame(
                    RenewCSRFrame(
                        id=2,
                        re=renewal.id,
                        p=RenewCSRPayload(
                            csr=next_request.public_bytes(Encoding.PEM).decode("ascii")
                        ),
                    )
                )
            )
            renewed = await _frame(first)
            assert isinstance(renewed, RenewedFrame) and renewed.re == 2
            staged = await store.identity(DEVICE)
            assert staged is not None and staged.pending is not None
            assert staged.registration.public_key == device_key.public_key().public_bytes_raw()
            assert (
                staged.pending.registration.public_key == next_key.public_key().public_bytes_raw()
            )
            snapshot = {
                "accelerators": {"gpus": [{"vendor": "NVIDIA", "model": "fixture", "vram_gb": 8}]},
                "environment": {"docker": "fixture", "slurm": "fixture"},
                "display_power": {"desktop": True},
            }
            report = InventoryPayload(
                full=True,
                hash=inventory_digest(snapshot, ("network",)).hex(),
                data=snapshot,
                excluded=["network"],
            )
            await first.send(encode_frame(InventoryFrame(id=3, p=report)))
            await first.send(encode_frame(PingFrame(id=4, p=TimestampPayload(ts=123))))
            pong = await _frame(first)
            assert isinstance(pong, PongFrame) and pong.re == 4 and pong.p.ts == 123
            stored = await store.get(OWNER, DEVICE)
            assert (
                stored is not None
                and stored.inventory == snapshot
                and stored.excluded == ("network",)
            )
            ads = await store.list_ads(OWNER, DEVICE)
            assert [ad.capability for ad in ads] == [
                "compute.job",
                "desktop.view",
                "files.read",
                "scheduler.slurm",
                "shell.exec",
            ]
            await first.send(
                encode_frame(InventoryFrame(id=5, p=report.model_copy(update={"hash": "0" * 64})))
            )
            denied_report = await _frame(first)
            assert isinstance(denied_report, ErrorFrame) and denied_report.re == 5
            after_bad = await store.get(OWNER, DEVICE)
            assert after_bad is not None and after_bad.inventory == snapshot
            delta = InventoryPayload(
                full=False,
                hash=inventory_digest(
                    {"display_power": {"desktop": True}}, ("accelerators", "environment")
                ).hex(),
                data={},
                excluded=["accelerators", "environment"],
            )
            await first.send(encode_frame(InventoryFrame(id=6, p=delta)))
            await first.send(encode_frame(PingFrame(id=7, p=TimestampPayload(ts=124))))
            assert isinstance(await _frame(first), PongFrame)
            reduced = await store.get(OWNER, DEVICE)
            assert reduced is not None and reduced.inventory == {"display_power": {"desktop": True}}
            assert [ad.capability for ad in await store.list_ads(OWNER, DEVICE)] == [
                "desktop.view",
                "files.read",
                "shell.exec",
            ]

        next_context = ssl.create_default_context(cafile=cert)
        next_cert = tmp_path / "device-renewed.pem"
        next_cert.write_text(renewed.p.certificate_pem, encoding="ascii")
        next_context.load_cert_chain(
            next_cert, _key_file(tmp_path / "device-renewed-key.pem", next_key)
        )
        async with connect(endpoint, ssl=device_context, proxy=None) as retry:
            await _hello(retry)
            assert isinstance(await _frame(retry), WelcomeFrame)
            assert isinstance(await _frame(retry), RenewFrame)
            async with connect(endpoint, ssl=next_context, proxy=None) as second:
                await _hello(second)
                assert isinstance(await _frame(second), WelcomeFrame)
                with pytest.raises(ConnectionClosed) as replaced:
                    await retry.recv()
                assert replaced.value.rcvd is not None and replaced.value.rcvd.code == 4409
                active = await store.identity(DEVICE)
                assert active is not None and active.pending is None
                assert active.registration.public_key == next_key.public_key().public_bytes_raw()
                async with connect(endpoint, ssl=device_context, proxy=None) as old:
                    await _hello(old)
                    with pytest.raises(ConnectionClosed) as denied:
                        await old.recv()
                    assert denied.value.rcvd is not None and denied.value.rcvd.code == 4401
                online = await store.get(OWNER, DEVICE)
                assert online is not None and online.status == "online"
                # A separate pool publishes the committed change to the listener.
                assert await store.revoke(OWNER, DEVICE, clock.now())
                assert isinstance(await _frame(second), RevokedFrame)
                with pytest.raises(ConnectionClosed) as revoked:
                    await second.recv()
                assert revoked.value.rcvd is not None and revoked.value.rcvd.code == 4401


@pytest.mark.integration
async def test_signed_challenge_binds_proof_and_missed_heartbeats_go_offline(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    store, device_key, _ = await _seed(registry_db, secrets, clock)
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                secrets_dir=secrets,
                features=frozenset({"m1"}),
                public_url=f"http://127.0.0.1:{port}",
                device_endpoint=f"wss://localhost:{port}/device/v4",
                device_auth="challenge",
                device_heartbeat_s=1,
            )
        )
        app.state.device_clock = clock
        server = uvicorn.Server(uvicorn.Config(app, ws="websockets-sansio", log_config=None))
        runner = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(15):
                while not server.started or await app.state.databases.get() is None:
                    if runner.done():
                        await runner
                        pytest.fail("Challenge gateway stopped before startup")
                    await asyncio.sleep(0.01)
                endpoint = f"ws://127.0.0.1:{port}/device/v4"
                async with connect(endpoint, proxy=None) as peer:
                    await _hello(peer)
                    challenge = await _frame(peer)
                    assert isinstance(challenge, ChallengeFrame) and challenge.re == 1
                    signature = device_key.sign(
                        proof_message(challenge.p.nonce, DEVICE, challenge.p.server_time)
                    )
                    proof = ProofFrame(id=2, re=challenge.id, p=ProofPayload(signature=signature))
                    await peer.send(encode_frame(proof))
                    assert isinstance(await _frame(peer), WelcomeFrame)
                    assert isinstance(await _frame(peer), PingFrame)
                    assert isinstance(await _frame(peer), PingFrame)
                    with pytest.raises(ConnectionClosed) as quiet:
                        await peer.recv()
                    assert quiet.value.rcvd is not None and quiet.value.rcvd.code == 4408
                while (
                    status := await store.get(OWNER, DEVICE)
                ) is not None and status.status != "offline":
                    await asyncio.sleep(0.01)
                assert status is not None

                async with connect(endpoint, proxy=None) as replay:
                    await _hello(replay)
                    fresh = await _frame(replay)
                    assert isinstance(fresh, ChallengeFrame) and fresh.p.nonce != challenge.p.nonce
                    await replay.send(encode_frame(ProofFrame(id=2, re=fresh.id, p=proof.p)))
                    with pytest.raises(ConnectionClosed) as refused:
                        await replay.recv()
                    assert refused.value.rcvd is not None and refused.value.rcvd.code == 4401
        finally:
            server.should_exit = True
            await runner


@asynccontextmanager
async def _mtls_session(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path, features: list[str]
):
    secrets = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    _, device_key, device_pem = await _seed(registry_db, secrets, clock)
    cert, key = _server_certificate(tmp_path, clock)
    with _loopback_socket() as reservation:
        port = reservation.getsockname()[1]
    endpoint = f"wss://127.0.0.1:{port}/device/v4"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m6"}),
            public_url="http://127.0.0.1:8000",
            device_endpoint=endpoint,
            device_port=port,
            device_tls_cert=cert,
            device_tls_key=key,
        )
    )
    app.state.device_clock = clock
    device_context = ssl.create_default_context(cafile=cert)
    device_cert = tmp_path / "device.pem"
    device_cert.write_bytes(device_pem)
    device_context.load_cert_chain(device_cert, _key_file(tmp_path / "device-key.pem", device_key))
    async with app.router.lifespan_context(app), asyncio.timeout(15):
        while await app.state.databases.get() is None:
            await asyncio.sleep(0.01)
        async with connect(endpoint, ssl=device_context, proxy=None) as peer:
            await peer.send(
                encode_frame(
                    HelloFrame(
                        id=1,
                        p=HelloPayload(
                            versions=[4],
                            features=features,
                            client_version="0.1.3",
                            device_id=str(DEVICE),
                        ),
                    )
                )
            )
            welcome = await _frame(peer)
            assert isinstance(welcome, WelcomeFrame)
            yield peer, app.state.device_links, welcome


@pytest.mark.integration
async def test_outbox_over_mtls_rejects_an_unissued_dispatch(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    async with _mtls_session(
        migrated_database, registry_db, tmp_path, ["invoke.v1", "jobs.v1", "outbox"]
    ) as (peer, _, welcome):
        assert "outbox" in welcome.p.features
        report = OutboxItem(
            seq=2,
            epoch=1,
            dispatch_id=str(UUID(int=387)),
            run_id=str(UUID(int=389)),
            kind="run.result",
            payload={"exit_code": 0, "timed_out": False},
        )
        await peer.send(encode_frame(OutboxBatchFrame(id=2, p=OutboxBatch(items=[report]))))
        response = await _frame(peer)
        assert isinstance(response, OutboxAckFrame) and response.re == 2
        assert [(r.seq, r.result) for r in response.p.results] == [(2, "rejected")]


@pytest.mark.integration
async def test_route_timing_uses_the_authenticated_target_and_tracks_file_throughput(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
):
    key = UUID(int=978)
    features = ["invoke.v1", "files.v2", "via." + key.hex]
    async with _mtls_session(migrated_database, registry_db, tmp_path, features) as (
        peer,
        links,
        _,
    ):
        (target,) = links.routed()
        assert target.target == DEVICE and target.link == key and not target.busy
        with pytest.raises(DeviceUnavailable):
            await links.route_rtt(replace(target, connection=UUID(int=398)))
        timing = asyncio.create_task(links.route_rtt(target))
        ping = await _frame(peer)
        assert isinstance(ping, PingFrame)
        await peer.send(encode_frame(PongFrame(id=2, re=ping.id, p=ping.p)))
        assert 0 <= await timing < 5000
        meter = links.transfer_meter(target.owner, DEVICE)
        request = asyncio.create_task(
            links.invoke(
                target.owner,
                DEVICE,
                "files.read",
                {"version": "v1", "offset": 0, "length": 24576},
                run_id=UUID(int=979),
                timeout_s=3,
            )
        )
        call = await _frame(peer)
        assert isinstance(call, InvokeFrame)
        await peer.send(
            encode_frame(
                ResultFrame(
                    id=3,
                    re=call.id,
                    p=ResultPayload(
                        ok=True, data={"version": "v1", "offset": 0, "data": "a" * 32768}
                    ),
                )
            )
        )
        answer = await request
        assert answer.ok
        assert links.routed()[0].mbps is None
        assert meter
        meter(24576)
        (sampled,) = links.routed()
        assert sampled.busy and sampled.mbps and sampled.mbps > 0
        with pytest.raises(DeviceUnavailable):
            await links.route_rtt(replace(target, owner=UUID(int=77)))


@pytest.mark.integration
@pytest.mark.parametrize("case", ["ready", "missing", "revoked"])
async def test_stdio_split_dispatch_on_isolated_mtls(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path, case: str
) -> None:
    features = ["invoke.v1"]
    if case != "missing":
        features.append("connector.stdio.v1")
    async with _mtls_session(migrated_database, registry_db, tmp_path, features) as (
        peer,
        links,
        welcome,
    ):
        session = UUID(int=7002)
        target = DeviceStdio(DEVICE, "papers")
        clock = FakeClock(SystemClock().now())
        devices = DeviceConnectors(
            links,
            PostgresDeviceRegistry(registry_db, PostgresEventLog(registry_db, clock)),
            lambda: session,
        )
        if case == "missing":
            assert "connector.stdio.v1" not in welcome.p.features
            with pytest.raises(DeviceUnavailable):
                await devices.require(OWNER, target)
            return
        assert "connector.stdio.v1" in welcome.p.features
        with pytest.raises(DeviceUnavailable):
            await links.invoke(
                OWNER.user_id, DEVICE, "connector.call", {"session": session.hex}, run_id=session
            )
        checks = []

        async def guard() -> None:
            checks.append(True)
            if case == "revoked":
                raise PermissionError

        pending = asyncio.create_task(
            devices.call(OWNER, target, discover_tools([TOOL])[0], {"item": "bound"}, guard)
        )
        async with asyncio.timeout(10):
            start = await _frame(peer)
            assert isinstance(start, InvokeFrame) and start.p.op == "connector.open"
            assert start.p.args == {"session": session.hex, "command_ref": "papers", "hold": True}
            assert not checks
            await peer.send(
                encode_frame(ResultFrame(id=2, re=start.id, p=ResultPayload(ok=True, data=[TOOL])))
            )
            sent = await _frame(peer)
            assert isinstance(sent, InvokeFrame) and checks == [True]
            assert sent.p.run_id == start.p.run_id == str(session)
            if case == "revoked":
                assert sent.p.op == "connector.close" and "arguments" not in sent.p.args
                await peer.send(
                    encode_frame(ResultFrame(id=3, re=sent.id, p=ResultPayload(ok=True)))
                )
                with pytest.raises(PermissionError):
                    await pending
            else:
                assert sent.p.op == "connector.call" and sent.p.args["arguments"] == {
                    "item": "bound"
                }
                await peer.send(
                    encode_frame(
                        ResultFrame(
                            id=3,
                            re=sent.id,
                            p=ResultPayload(
                                ok=True, data={"content": [{"type": "text", "text": "ok"}]}
                            ),
                        )
                    )
                )
                result = await pending
                assert result.text == "ok" and result.trust == "untrusted"


@pytest.mark.integration
@pytest.mark.parametrize(
    "advertised",
    [
        ["invoke.v1", "relay.v1"],
        ["invoke.v1", "relay.enroll.v1"],
        ["invoke.v1", "relay.v1", "relay.enroll.v1"],
    ],
)
async def test_enrollment_tunnel_over_mtls_requires_both_relay_features(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path, advertised: list[str]
):
    async with _mtls_session(migrated_database, registry_db, tmp_path, advertised) as (
        peer,
        links,
        welcome,
    ):
        args = {"link": str(UUID(int=7000)), "alias": "gpu2"}
        request = links.invoke(
            OWNER.user_id, DEVICE, "relay.enroll", args, run_id=UUID(int=7001), timeout_s=3
        )
        if len(advertised) < 3:
            assert "relay.enroll.v1" not in welcome.p.features
            with pytest.raises(DeviceUnavailable):
                await request
            return
        assert "relay.enroll.v1" in welcome.p.features
        pending = asyncio.create_task(request)
        frame = await _frame(peer)
        assert (
            isinstance(frame, InvokeFrame) and frame.p.op == "relay.enroll" and frame.p.args == args
        )
        await peer.send(
            encode_frame(
                ResultFrame(id=2, re=frame.id, p=ResultPayload(ok=True, data={"port": 17557}))
            )
        )
        assert (await pending).data == {"port": 17557}
