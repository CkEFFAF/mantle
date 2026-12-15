"""Actual sessions, PostgreSQL and local objects. Hold device replies to test fencing."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_device_files import PASSWORD
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db
from test_library import put

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.files.service import Library
from mantle.gateway.app import create_app
from mantle.gateway.device_work import bridge
from mantle.runtime.protocol import DeviceView, InvokeOutcome
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.transfers import PostgresTransferStore
from mantle.substrate.transfers_protocol import TransferMissing

URL = "/v1/transfers/from-library"
CONFIRM = {"X-Mantle-Confirm": "files.write"}


@pytest.fixture
async def source_db(
    registry_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    # The registry fixture owns the users and events. Release our library rows first.
    try:
        yield registry_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.upload_sessions WHERE owner_id=%s",
                "DELETE FROM public.library_items WHERE owner_id=%s",
                "DELETE FROM public.blobs WHERE owner_id=%s",
                "DELETE FROM public.idempotency_keys WHERE owner_id=%s",
                "DELETE FROM admin.jobs WHERE owner_id=%s AND kind LIKE 'library.%%'",
                "DELETE FROM public.scopes WHERE owner_id=%s AND kind='user'",
            ):
                conn.execute(sql, (OWNER.user_id,))


@pytest.mark.integration
async def test_library_admission_and_resume(
    migrated_database: DatabaseUrls, source_db: Database, tmp_path: Path
) -> None:
    origin = "https://library.example.test"
    secrets = tmp_path / "keys"
    await _seed(source_db, secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            secrets_dir=secrets,
            storage_path=tmp_path / "objects",
            s3_endpoint=None,
            s3_bucket=None,
            s3_access_key=None,
            s3_secret_key=None,
            features=frozenset({"m1", "m2", "m4", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.158", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as other,
        asyncio.timeout(30),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)
        state = app.state
        lib = Library(
            PostgresLibraryStore(db, state.library_clock),
            state.library_objects,
            state.library_staging,
            OWNER,
            state.library_clock,
            state.library_ids,
            state.library_quota,
        )
        entry = await put(lib, "notes.txt", b"first")
        body = {
            "item_id": str(entry.id),
            "version_id": str(entry.current_version_id),
            "to_device": str(DEVICE),
            "to_path": "/work/notes.txt",
        }

        async def login(client, ctx):
            user = await auth.user_by_id(ctx.user_id)
            digest = await state.password_hasher.hash_new(
                PASSWORD, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            result = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
            )
            assert result.status_code == 200
            return {CSRF_HEADER: result.json()["csrf_token"]}

        assert (await owner.post(URL, headers=CONFIRM, json=body)).status_code == 401
        alice = await login(owner, OWNER)
        assert (await owner.get("/v1/features")).json()["library_transfers"] is True
        bob = await login(other, OTHER)
        confirmed = alice | CONFIRM
        assert (await owner.post(URL, headers=CONFIRM, json=body)).status_code in (401, 403)
        assert (await owner.post(URL, headers=alice, json=body)).status_code == 403
        assert (await other.post(URL, headers=bob | CONFIRM, json=body)).status_code == 404
        for change, code in [
            ({"on_conflict": "overwrite"}, 422),
            ({"to_path": "/work/../other"}, 422),
            ({"to_path": "relative"}, 422),
            ({"to_path": "/work/"}, 422),
            ({"version_id": str(UUID(int=8))}, 409),
        ]:
            assert (
                await owner.post(URL, headers=confirmed, json=body | change)
            ).status_code == code

        connection = Mock()
        ready = asyncio.Event()
        device = DeviceView(DEVICE, "laptop", True, frozenset({"files.v2", "transfer.v1"}))
        endpoints = []

        async def owned(ctx, key):
            return next((d for d in endpoints if ctx == OWNER and d.id == key), None)

        async def hold(ctx, device_id, op, args, **kwargs):
            assert ctx == OWNER and device_id == DEVICE and op == "files.write"
            if args["mode"] == "abort":
                return InvokeOutcome(True, {})
            assert args["mode"] == "status" and not args["overwrite"]
            ready.set()
            await asyncio.Event().wait()

        # Ownership must not depend on the first page of devices.
        connection.devices.side_effect = AssertionError("paged discovery cannot prove ownership")
        connection.owned = owned
        connection.with_file_guard = lambda guard: connection
        connection.invoke = hold
        app.dependency_overrides[bridge] = lambda: connection
        assert (await owner.post(URL, headers=confirmed, json=body)).status_code == 404
        endpoints[:] = [replace(device, online=False)]
        assert (await owner.post(URL, headers=confirmed, json=body)).status_code == 503
        endpoints[:] = [replace(device, features=frozenset({"files.v2"}))]
        assert (await owner.post(URL, headers=confirmed, json=body)).status_code == 409
        assert (await owner.get("/v1/transfers")).json()["items"] == []
        endpoints[:] = [device]
        store = PostgresTransferStore(db)

        async def pause():
            ready.clear()
            result = await owner.post(URL, headers=confirmed, json=body)
            assert result.status_code == 202, result.text
            data = result.json()
            assert data["source_device"] is None and data["source_path"] == "notes.txt"
            assert data["source_item"] == str(entry.id)
            assert data["source_version"] == body["version_id"]
            await ready.wait()
            old = "/v1/transfers/" + data["id"]
            assert (await owner.get("/v1/transfers")).json()["items"] == []
            assert (await owner.get(old)).status_code == 404
            assert (await owner.post(old + "/cancel", headers=alice)).status_code == 404
            queue = "/v1/transfers/queue/recent"
            assert (await owner.get(queue)).json()["items"][0]["id"] == data["id"]
            assert (await other.get(queue)).json()["items"] == []
            path = URL + "/" + data["id"]
            assert (await other.get(path)).status_code == 404
            assert (await owner.post(path + "/pause", headers=alice)).status_code == 200
            return path

        path = await pause()
        ready.clear()
        assert (await owner.post(path + "/resume", headers=alice)).status_code == 200
        await ready.wait()
        assert (await owner.post(path + "/pause", headers=alice)).status_code == 200
        updated = await put(lib, "notes.txt", b"second", item=entry.id, expected=entry.version)
        assert (await owner.post(path + "/resume", headers=alice)).status_code == 409
        previous = (await store.recent(OWNER))[0]
        with pytest.raises(TransferMissing):
            await store.create(OWNER, replace(previous, id=UUID(int=1234)))
        assert (await owner.post(path + "/cancel", headers=alice)).status_code == 200
        body["version_id"] = str(updated.current_version_id)
        path = await pause()
        await lib.change(updated.id, updated.version, action="delete")
        assert (await owner.post(path + "/resume", headers=alice)).status_code == 404
        assert (await owner.post(path + "/cancel", headers=alice)).status_code == 200
        assert all(row.status == "cancelled" for row in await store.recent(OWNER))
