"""Recover a disposable instance, then reconnect its enrolled v4 device over mutual TLS."""

import asyncio
import hashlib
import json
import os
import secrets
import ssl
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls
from device_sync_support import seed_dispatches
from httpx2 import ASGITransport, AsyncClient
from isolated_postgres import assert_bootstrap_privileges, isolated_database
from mantle_protocol import (
    OutboxAckFrame,
    OutboxBatch,
    OutboxBatchFrame,
    OutboxItem,
    PingFrame,
    PongFrame,
    TimestampPayload,
    WelcomeFrame,
    encode_frame,
)
from pydantic import SecretStr
from test_device_links import (
    _frame,
    _hello,
    _key_file,
    _loopback_socket,
    _seed,
    _server_certificate,
)
from test_device_store import DEVICE, OTHER, OWNER
from test_library import put
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidMessage

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.passwords import PasswordHasher
from mantle.auth.second_factor import totp_code
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.roles import SCHEMA_HEAD
from mantle.core.secrets import init_secrets, load_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.service import Library
from mantle.gateway.app import create_app
from mantle.ops.backup import KdfParameters, create_backup, restore_backup
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.auth_protocol import TOTP_INTERVAL, CredentialRecord, UserRecord
from mantle.substrate.backup import PostgresBackupDatabase
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database, database_revision
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_protocol import Missing
from mantle.substrate.sync import PostgresDeviceSync
from mantle.substrate.sync_protocol import Dispatch, Report

PAYLOAD = b"Mantle restore drill, synthetic fixture.\n"
PREVIOUS = "0050a"
ORIGIN = "https://mantle.example.test"
PASSWORD_KDF = PasswordKdfSettings(time_cost=1, memory_cost_kib=1024)
REVOKED = UUID(int=1499)
BOT = UUID(int=1500)
STEP = Dispatch(UUID(int=1501), UUID(int=1502), DEVICE, 1, 0)
RESULT = Report(
    1, STEP.id, STEP.run_id, STEP.epoch, "run.result", {"exit_code": 0, "timed_out": False}
)


async def seed_accounts(
    db: Database, directory: Path, clock: FakeClock, password: str, seed: bytes
) -> None:
    init_secrets(directory)
    keys = load_secrets(directory)
    auth = PostgresAuthStore(db)
    now = clock.now()
    name, email = "restore_user", "restore@example.test"
    hashed = await PasswordHasher(keys.password_pepper, PASSWORD_KDF).hash_new(
        password, username=name, email=email
    )
    await auth.create_user(
        UserRecord(OWNER.user_id, name, email, hashed, "active", now, mfa_enabled=True)
    )
    await auth.create_user(
        UserRecord(
            OTHER.user_id, "restore_other", "other@example.test", "fixture-only", "active", now
        )
    )
    credential_id = UUID(int=1503)
    encrypted = CredentialCipher(keys.data_key).encrypt(credential_id, seed)
    await auth.add_credential(
        CredentialRecord(
            credential_id,
            OWNER.user_id,
            "totp",
            now,
            secret=encrypted.ciphertext,
            key_version=encrypted.key_id,
            confirmed_at=now,
        )
    )


async def verify_sign_in(client: AsyncClient, password: str, seed: bytes, clock: FakeClock) -> None:
    login = await client.post(
        "/v1/auth/login", json={"login": "restore_user", "password": password}
    )
    assert login.status_code == 200 and login.json()["mfa_required"] is True
    assert (await client.get("/v1/me")).status_code == 401
    completed = await client.post(
        "/v1/auth/mfa",
        json={"code": totp_code(seed, int(clock.now().timestamp()) // TOTP_INTERVAL)},
        headers={CSRF_HEADER: login.json()["csrf_token"]},
    )
    assert completed.status_code == 200
    session = await client.get("/v1/auth/session")
    assert session.status_code == 200 and session.json()["user_id"] == str(OWNER.user_id)
    assert session.json()["mfa_pending"] is False


async def replay_receipt(peer: ClientConnection) -> None:
    report = OutboxItem(
        seq=RESULT.seq,
        epoch=RESULT.epoch,
        dispatch_id=str(RESULT.dispatch_id),
        run_id=str(RESULT.run_id),
        kind=RESULT.kind,
        payload=RESULT.payload,
    )
    await peer.send(encode_frame(OutboxBatchFrame(id=3, p=OutboxBatch(items=[report]))))
    ack = await _frame(peer)
    assert isinstance(ack, OutboxAckFrame) and ack.re == 3
    assert [(r.seq, r.result) for r in ack.p.results] == [(RESULT.seq, "duplicate")]


def library(db: Database, storage: Path, clock: FakeClock) -> Library:
    return Library(
        PostgresLibraryStore(db, clock),
        LocalBlobs(storage),
        Staging(storage),
        OWNER,
        clock,
        UUID7Source(clock),
        1_000_000,
    )


@pytest.mark.integration
async def test_preflight_needs_one_schema_revision(database_urls: DatabaseUrls) -> None:
    with isolated_database(database_urls) as target:
        assert await database_revision(target.app) is None
        with psycopg.connect(target.owner, autocommit=True) as conn:
            conn.execute(
                "CREATE TABLE public.alembic_version (version_num varchar(32) PRIMARY KEY)"
            )
            conn.execute("GRANT SELECT ON public.alembic_version TO mantle_app")
            assert await database_revision(target.app) is None
            insert = "INSERT INTO public.alembic_version (version_num) VALUES (%s)"
            conn.execute(insert, (PREVIOUS,))
            assert await database_revision(target.app) == PREVIOUS
            conn.execute(insert, (SCHEMA_HEAD,))
            assert await database_revision(target.app) is None


@pytest.mark.integration
@pytest.mark.parametrize("source_head", [PREVIOUS, "0056"])
async def test_backup_reconnect(
    database_urls: DatabaseUrls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source_head: str
) -> None:
    """The old database and original server files are gone before starting the target."""
    config = Config(str(ROOT / "alembic.ini"))
    clock = FakeClock(SystemClock().now())
    archive = tmp_path / "archive"
    client_cert = tmp_path / "device.pem"
    client_key = tmp_path / "device-key.pem"
    revoked_cert = tmp_path / "revoked.pem"
    revoked_key = tmp_path / "revoked-key.pem"
    passphrase = secrets.token_urlsafe(32)
    password, seed = secrets.token_urlsafe(32), secrets.token_bytes(20)
    backup = PostgresBackupDatabase()
    started = perf_counter()
    with isolated_database(database_urls) as source, TemporaryDirectory(dir=tmp_path) as original:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", source.owner)
        command.upgrade(config, source_head)
        home = Path(original)
        old_store, old_keys = home / "storage", home / "keys"
        db = await Database.open(source.app, min_size=1, max_size=2)
        try:
            await seed_accounts(db, old_keys, clock, password, seed)
            _, key, pem = await _seed(db, old_keys, clock)
            client_cert.write_bytes(pem)
            _key_file(client_key, key)
            registry, old_key, old_cert = await _seed(db, old_keys, clock, device_id=REVOKED)
            revoked_cert.write_bytes(old_cert)
            _key_file(revoked_key, old_key)
            assert await registry.revoke(OWNER, REVOKED, clock.now())
            entry = await put(library(db, old_store, clock), "fixture.txt", PAYLOAD)
            await PostgresBotStore(db, PostgresEventLog(db, clock)).create(
                OWNER, BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template()), clock.now()
            )
            await seed_dispatches(db, [STEP.run_id], [STEP.id], owner=OWNER, bot=BOT, device=DEVICE)
            sync = PostgresDeviceSync(db, clock)
            assert await sync.receive(OWNER, DEVICE, [RESULT], clock.now()) == ["applied"]
        finally:
            await db.close()
        result = create_backup(
            database=backup,
            database_url=source.backup,
            storage=old_store,
            secrets_dir=old_keys,
            destination=archive,
            passphrase=passphrase,
            schema_head=source_head,
            version=version("mantle"),
            kdf=KdfParameters(time_cost=1, memory_cost=1024, parallelism=1),
        )
        assert result.blobs == 1
    assert not home.exists()
    restored_at = perf_counter()
    storage, keys = tmp_path / "storage", tmp_path / "keys"
    with isolated_database(database_urls) as target:
        manifest = restore_backup(
            destination=archive,
            run_id=result.run_id,
            database=backup,
            superuser_url=target.admin,
            storage=storage,
            secrets_dir=keys,
            passphrase=passphrase,
        )
        assert manifest["schema_head"] == source_head and manifest["run_id"] == result.run_id
        with psycopg.connect(target.admin) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchall() == [
                (source_head,)
            ]
        # A separate process gets only the app DSN and cannot run migrations.
        assert await database_revision(target.owner) is None
        assert await database_revision(target.backup) is None
        assert await database_revision(target.admin) is None
        environment = {k: v for k, v in os.environ.items() if not k.startswith(("MANTLE_", "PG"))}
        environment.update(
            MANTLE_DATABASE_URL=target.app,
            MANTLE_BACKUP_PASSPHRASE=passphrase,
            MANTLE_SECRETS_DIR=str(keys),
        )
        check = await asyncio.to_thread(
            subprocess.run,
            [
                sys.executable,
                "-c",
                "from mantle.gateway.admin import main; raise SystemExit(main())",
                "upgrade",
                "--dry-run",
                "--from",
                str(archive),
                "--work-dir",
                str(tmp_path),
                "--to",
                version("mantle"),
            ],
            env=environment,
            capture_output=True,
            timeout=30,
            check=False,
        )
        assert check.returncode == 0
        plan = json.loads(check.stdout)
        assert plan["dry_run"] and plan["backup_run"] == result.run_id
        assert plan["source_revision"] == source_head and plan["target_revision"] == SCHEMA_HEAD
        assert await database_revision(target.app) == source_head
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", target.owner)
        command.upgrade(config, "head")
        with psycopg.connect(target.admin) as conn:
            assert_bootstrap_privileges(conn)
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchall() == [
                (SCHEMA_HEAD,)
            ]
        # The deployment supplies a new gateway endpoint certificate. The client
        # keeps the key and device certificate it received on the source instance.
        cert, key_path = _server_certificate(tmp_path, clock)
        with _loopback_socket() as reservation:
            port = reservation.getsockname()[1]
        endpoint = f"wss://127.0.0.1:{port}/device/v4"
        app = create_app(
            Settings(
                database_url=SecretStr(target.app),
                secrets_dir=keys,
                storage_path=storage,
                s3_endpoint=None,
                s3_bucket=None,
                s3_access_key=None,
                s3_secret_key=None,
                features=frozenset({"m1", "m2", "m4", "m6"}),
                public_url=ORIGIN,
                password_kdf=PASSWORD_KDF,
                device_port=port,
                device_host="127.0.0.1",
                device_auth="mtls",
                device_endpoint=endpoint,
                device_tls_cert=cert,
                device_tls_key=key_path,
            )
        )
        app.state.device_clock = clock
        app.state.login_clock = clock
        app.state.mfa_clock = clock
        context = ssl.create_default_context(cafile=cert)
        async with app.router.lifespan_context(app), asyncio.timeout(30):
            while (restored := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            async with AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as client:
                assert (await client.get("/v1/ready")).status_code == 200
                await verify_sign_in(client, password, seed, clock)
            files = library(restored, storage, clock)
            sync = PostgresDeviceSync(restored, clock)
            assert await sync.outcome(OWNER, STEP, clock.now()) == RESULT.payload
            assert await sync.outcome(OTHER, STEP, clock.now()) is None
            row, blob = await files.content(entry.id)
            assert row.current_version_id == entry.current_version_id
            assert blob.sha256 == hashlib.sha256(PAYLOAD).hexdigest()
            stream = await files.stream(blob, 0, blob.size)
            assert b"".join([block async for block in stream]) == PAYLOAD
            async with files.store.transaction(OTHER) as tx:
                with pytest.raises(Missing):
                    await tx.item(entry.id)
            # The same query must also isolate tenants without the repository's owner predicate.
            by_id = "SELECT current_version_id FROM public.library_items WHERE id=$1"
            async with restored.tenant_transaction(OWNER) as conn:
                assert await conn.fetchval(by_id, entry.id) == entry.current_version_id
            async with restored.tenant_transaction(OTHER) as conn:
                assert await conn.fetchrow(by_id, entry.id) is None
            with pytest.raises((InvalidMessage, OSError)):
                async with connect(endpoint, ssl=context, proxy=None):
                    pytest.fail("A client without a device certificate connected")
            revoked = ssl.create_default_context(cafile=cert)
            revoked.load_cert_chain(revoked_cert, revoked_key)
            async with connect(endpoint, ssl=revoked, proxy=None) as denied:
                with pytest.raises(ConnectionClosed) as refusal:
                    await _hello(denied, REVOKED)
                    await denied.recv()
                assert refusal.value.rcvd is not None and refusal.value.rcvd.code == 4401
            context.load_cert_chain(client_cert, client_key)
            async with connect(endpoint, ssl=context, proxy=None) as peer:
                await _hello(peer, features=["invoke.v1", "jobs.v1", "outbox"])
                welcome = await _frame(peer)
                assert isinstance(welcome, WelcomeFrame) and "outbox" in welcome.p.features
                await peer.send(encode_frame(PingFrame(id=2, p=TimestampPayload(ts=123))))
                pong = await _frame(peer)
                assert isinstance(pong, PongFrame) and pong.re == 2 and pong.p.ts == 123
                assert app.state.device_links.online(OWNER.user_id, DEVICE) is not None
                assert app.state.device_links.online(OTHER.user_id, DEVICE) is None
                await replay_receipt(peer)
                assert await sync.outcome(OWNER, STEP, clock.now()) == RESULT.payload
        with psycopg.connect(target.admin) as conn:
            assert set(
                conn.execute(
                    "SELECT id,owner_id,revoked_at IS NOT NULL FROM public.devices"
                ).fetchall()
            ) == {(DEVICE, OWNER.user_id, False), (REVOKED, OWNER.user_id, True)}
    if report := os.getenv("MANTLE_TEST_RECOVERY_REPORT"):
        evidence = {
            "fixture": "synthetic-local-mtls",
            "source_revision": source_head,
            "restored_revision": SCHEMA_HEAD,
            "source_removed": True,
            "readiness": True,
            "bootstrap_privileges_checked": True,
            "read_only_upgrade_preflight": True,
            "password_and_totp_sign_in": True,
            "file_sha256_matches": True,
            "other_tenant_denied": True,
            "library_item_rls_checked": True,
            "outbox_receipt_preserved_and_deduplicated": True,
            "missing_client_certificate_rejected": True,
            "revoked_certificate_rejected": True,
            "original_certificate_heartbeat": True,
            "restore_and_reconnect_seconds": round(perf_counter() - restored_at, 3),
            "total_seconds": round(perf_counter() - started, 3),
        }
        if source_head != PREVIOUS:
            report = str(Path(report).with_suffix(f".{source_head}.json"))
        with Path(report).open("x", encoding="utf-8") as handle:
            json.dump(evidence, handle, indent=2)
