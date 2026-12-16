"""Nightly M6 file copy with the built Web client, real gateway and a protocol v4 peer."""

import asyncio
import base64
import hashlib
import os
from pathlib import Path

import psycopg
import pytest
import uvicorn
from conftest import DatabaseUrls, psycopg_url
from mantle_protocol import ErrorCode, ErrorPayload, InvokePayload, ResultPayload
from pydantic import SecretStr
from test_device_files import PASSWORD, PeerFiles
from test_device_links import _loopback_socket, _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db
from test_library_transfer import source_db as source_db
from websockets.asyncio.client import connect

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.runtime.transfer import CHUNK
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from sim.device import SimulatedPeer

WEB = Path(__file__).resolve().parents[2] / "clients" / "web"
RANGE = 2 * 1024 * 1024
COPY = "/work/notes (1).txt"


class FileSource(PeerFiles):
    def __init__(self) -> None:
        super().__init__()
        self.content = b"".join(bytes([n]) * RANGE for n in (1, 2, 3, 4)) + b"tail"
        self.received: bytes | None = None
        self.version: str | None = None

    async def answer(self, call: InvokePayload) -> tuple[list[str], ResultPayload]:
        if call.op == "system.info":
            return [], ResultPayload(
                ok=True, data={"allowed": ["/work"], "file_service": "files.v2"}
            )
        args = call.args
        if call.op == "files.stat" and args["path"] == COPY:
            assert args["hash"] is False
            return [], ResultPayload(
                ok=False, error=ErrorPayload(code=ErrorCode.NOT_FOUND, message="Available")
            )
        if call.op == "files.write":
            assert args["path"] == COPY and args["overwrite"] is False
            assert args["offset"] == len(self.staged)
            if args["mode"] == "status":
                return [], ResultPayload(ok=True, data={"offset": 0})
            if args["mode"] == "stage":
                part = base64.b64decode(args["data"], validate=True)
                assert len(part) <= CHUNK
                digest = hashlib.sha256(part).hexdigest()
                assert args["chunk_sha256"] == digest
                assert self.version is None or self.version == args["source_version"]
                self.version = args["source_version"]
                self.staged.extend(part)
                return [], ResultPayload(
                    ok=True, data={"written": len(part), "chunk_sha256": digest}
                )
            assert args["mode"] == "commit" and self.received is None
            assert args["sha256"] == self.hash() and self.staged == self.content
            self.received = bytes(self.staged)
            return [], ResultPayload(ok=True, data={"path": COPY, "content_hash": self.hash()})
        assert call.op in {"files.list", "files.stat", "files.read"}
        return await super().answer(call)


async def _exercise(origin: str, source: FileSource) -> None:
    process = await asyncio.create_subprocess_exec(
        "node",
        "node_modules/@playwright/test/cli.js",
        "test",
        "--project=m6-journey",
        "--output=test-results/m6-journey",
        cwd=WEB,
        env={
            **os.environ,
            "MANTLE_WEB_E2E_URL": origin,
            "MANTLE_TEST_SOURCE": str(DEVICE),
            "MANTLE_TEST_DIGEST": source.hash(),
            "MANTLE_TEST_FIXTURE_PASSWORD": PASSWORD,
        },
    )
    try:
        assert await asyncio.wait_for(process.wait(), timeout=100) == 0
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()


def _check_published(database: DatabaseUrls, source: FileSource) -> None:
    owner = (OWNER.user_id,)
    with psycopg.connect(psycopg_url(database.admin)) as conn:
        items = conn.execute(
            "SELECT id, current_version_id, version FROM public.library_items WHERE owner_id=%s",
            owner,
        ).fetchall()
        assert len(items) == 1
        item, revision, version = items[0]
        assert version == 1
        assert str(revision) == source.version and source.received == source.content
        chunks = [
            hashlib.sha256(source.content[i : i + CHUNK]).hexdigest()
            for i in range(0, len(source.content), CHUNK)
        ]
        assert conn.execute(
            "SELECT sha256 FROM public.transfer_chunks WHERE owner_id=%s ORDER BY chunk_index",
            owner,
        ).fetchall() == [(digest,) for digest in chunks]
        manifest = hashlib.sha256(bytes.fromhex("".join(chunks))).hexdigest()
        assert conn.execute(
            "SELECT source_device,source_item,source_version,dest_device,dest->>'path',"
            "status,bytes_done,content_hash,manifest_sha256 FROM public.transfers WHERE owner_id=%s",
            owner,
        ).fetchall() == [
            (
                None,
                item,
                revision,
                DEVICE,
                COPY,
                "done",
                len(source.content),
                source.hash(),
                manifest,
            )
        ]
        assert conn.execute(
            "SELECT item_id, id, blob_sha256 FROM public.file_versions WHERE owner_id=%s", owner
        ).fetchall() == [(item, revision, source.hash())]
        assert conn.execute(
            "SELECT sha256, size, refcount FROM public.blobs WHERE owner_id=%s", owner
        ).fetchall() == [(source.hash(), len(source.content), 1)]
        received = {
            "1": hashlib.sha256(source.content[: 4 * RANGE]).hexdigest(),
            "2": hashlib.sha256(source.content[4 * RANGE :]).hexdigest(),
        }
        assert conn.execute(
            "SELECT completed_id, expected_sha256, prepared_sha256, received "
            "FROM public.upload_sessions WHERE owner_id=%s",
            owner,
        ).fetchall() == [(item, source.hash(), source.hash(), received)]
        assert conn.execute(
            "SELECT payload->>'item_id', payload->>'version' FROM public.events "
            "WHERE owner_id=%s AND type='library.item_created'",
            owner,
        ).fetchall() == [(str(item), "1")]


@pytest.mark.integration
async def test_browser_m6_library_copy(
    migrated_database: DatabaseUrls, source_db: Database, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    _, key, _ = await _seed(source_db, secrets, FakeClock(SystemClock().now()))
    source = FileSource()
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        origin = f"http://localhost:{port}"
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                database_pool_min_size=1,
                database_pool_max_size=8,
                secrets_dir=secrets,
                storage_path=tmp_path / "objects",
                s3_endpoint=None,
                s3_bucket=None,
                s3_access_key=None,
                s3_secret_key=None,
                web_dir=WEB / "dist",
                features=frozenset({"m1", "m2", "m4", "m6"}),
                public_url=origin,
                device_endpoint=f"wss://localhost:{port}/device/v4",
                device_auth="challenge",
                password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            )
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                ws="websockets-sansio",
                log_config=None,
                access_log=False,
                timeout_keep_alive=2,
                timeout_graceful_shutdown=5,
            )
        )
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(30):
                while not server.started or await app.state.databases.get() is None:
                    if serving.done():
                        await serving
                        pytest.fail("M6 browser gateway did not start")
                    await asyncio.sleep(0.05)
            auth = PostgresAuthStore(source_db)
            for tenant in (OWNER, OTHER):
                user = await auth.user_by_id(tenant.user_id)
                assert user is not None
                password_hash = await app.state.password_hasher.hash_new(
                    PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": password_hash})
            async with connect(f"ws://127.0.0.1:{port}/device/v4", proxy=None) as sock:
                peer = SimulatedPeer(
                    sock, features=("invoke.v1", "files.v2", "transfer.v1"), on_invoke=source.answer
                )
                await peer.start(DEVICE, key)
                try:
                    assert {"files.v2", "transfer.v1"}.issubset(peer.granted)
                    await _exercise(origin, source)
                    reads = [call for call in peer.invokes if call.op == "files.read"]
                    assert sum(call.args["offset"] == 0 for call in reads) == 1
                    _check_published(migrated_database, source)
                    assert all(call.args["version"] == "1:1" for call in reads)
                finally:
                    await peer.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, 15)
