"""Authenticated device file API on the real gateway, PostgreSQL and protocol v4."""

import asyncio
import base64
import hashlib
from datetime import timedelta
from pathlib import Path

import pytest
import uvicorn
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ErrorCode, ErrorPayload, InvokePayload, ResultPayload
from pydantic import SecretStr
from test_device_links import _loopback_socket, _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db
from websockets.asyncio.client import connect

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.files.device import CHUNK, MAX_CONTENT, DeviceFileService
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.library import PostgresLibraryUnit
from mantle.substrate.library_protocol import StorageUnavailable
from sim.device import SimulatedPeer

PATH = "/work/notes.txt"
ROOT = f"/v1/devices/{DEVICE}"
FILES = ROOT + "/files"
PASSWORD = "synthetic shared file test words"


class PeerFiles:
    def __init__(self):
        self.content = b"x" * CHUNK + b"tail"
        self.staged = bytearray()
        self.folders = []
        self.read_started = asyncio.Event()
        self.resume = asyncio.Event()
        self.resume.set()

    def hash(self):
        return hashlib.sha256(self.content).hexdigest()

    async def answer(self, call: InvokePayload) -> tuple[list[str], ResultPayload]:
        args = call.args
        meta = {"name": "notes.txt", "kind": "file", "size": len(self.content), "mtime": 1234.5}
        if args.get("path") == "/work/denied":
            return [], ResultPayload(
                ok=False, error=ErrorPayload(code=ErrorCode.FORBIDDEN, message="private diagnostic")
            )
        if args.get("path") == "/work/locked":
            return [], ResultPayload(
                ok=False,
                error=ErrorPayload(
                    code=ErrorCode.FORBIDDEN, message="The device user cannot access that path"
                ),
            )
        if call.op == "files.mkdir":
            if args["path"] in self.folders:
                return [], ResultPayload(
                    ok=False,
                    error=ErrorPayload(code=ErrorCode.ALREADY_EXISTS, message="sensitive"),
                )
            self.folders.append(args["path"])
            data = {"path": args["path"]}
        elif call.op == "files.list":
            data = {
                "path": "/work",
                "entries": [meta],
                "next_cursor": "notes.txt",
                "truncated": True,
            }
        elif call.op == "files.stat":
            data = {**meta, "path": PATH, "version": "1:1", "content_hash": self.hash()}
        elif call.op == "files.search":
            data = {"matches": [{**meta, "path": PATH}], "truncated": False}
        elif call.op == "files.read":
            self.read_started.set()
            await self.resume.wait()
            start = args["offset"]
            block = self.content[start : start + args["length"]]
            data = {
                "path": PATH,
                "size": len(self.content),
                "version": "1:1",
                "offset": start,
                "data": base64.b64encode(block).decode(),
                "eof": len(block) + start == len(self.content),
            }
        else:
            if args["mode"] == "abort":
                self.staged.clear()
                data = {"path": PATH, "written": 0}
            elif args["base_hash"] != self.hash():
                return [], ResultPayload(
                    ok=False,
                    error=ErrorPayload(
                        code=ErrorCode.VERSION_CONFLICT, message="sensitive details"
                    ),
                )
            elif args["mode"] == "stage":
                block = base64.b64decode(args["data"], validate=True)
                self.staged.extend(block)
                data = {"path": PATH, "written": len(block)}
            else:
                self.content = bytes(self.staged)
                self.staged.clear()
                data = {"path": PATH, "written": len(self.content), "content_hash": self.hash()}
        return [], ResultPayload(ok=True, data=data)


@pytest.mark.integration
async def test_device_files(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path, monkeypatch
):
    secrets = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    _, key, _ = await _seed(registry_db, secrets, clock)
    with _loopback_socket() as listener:
        origin = "https://files.example.test"
        port = listener.getsockname()[1]
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                database_pool_max_size=1,
                secrets_dir=secrets,
                features=frozenset({"m1", "m2", "m4"}),
                public_url=origin,
                device_endpoint=f"wss://localhost:{port}/device/v4",
                device_auth="challenge",
                password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            )
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app, ws="websockets-sansio", log_config=None, timeout_graceful_shutdown=5
            )
        )
        runner = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(30):
                while not server.started or await app.state.databases.get() is None:
                    if runner.done():
                        await runner
                        pytest.fail("Gateway stopped before startup")
                    await asyncio.sleep(0.01)
            auth = PostgresAuthStore(registry_db)

            async def login(client, ctx):
                user = await auth.user_by_id(ctx.user_id)
                pwd = await app.state.password_hasher.hash_new(
                    PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": pwd})
                r = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
                )
                assert r.status_code == 200
                return {CSRF_HEADER: r.json()["csrf_token"]}

            transport = ASGITransport(app=app, client=("192.0.2.158", 12345))
            async with (
                AsyncClient(transport=transport, base_url=origin) as owner,
                AsyncClient(transport=transport, base_url=origin) as guest,
                AsyncClient(transport=transport, base_url=origin) as unknown,
            ):
                headers = await login(owner, OWNER)
                other = await login(guest, OTHER)
                fs = PeerFiles()
                query = {"path": PATH}
                search = {"root": "/work", "query": "*.txt"}
                save = {**query, "base_hash": fs.hash()}
                for method, endpoint, kwargs in [
                    ("GET", "", {"params": {"path": "/work"}}),
                    ("GET", "/stat", {"params": query}),
                    ("GET", "/content", {"params": query}),
                    ("GET", "/download", {"params": query}),
                    ("POST", "/search", {"json": search}),
                    ("PUT", "/content", {"params": save, "content": b"hi"}),
                    ("POST", "/folder", {"json": {"path": "/work/new", "confirm": True}}),
                ]:
                    refused = await unknown.request(method, FILES + endpoint, **kwargs)
                    assert refused.status_code == 401
                    denied = await guest.request(method, FILES + endpoint, headers=other, **kwargs)
                    assert denied.status_code == 404
                offline = await owner.get(FILES, params=query)
                assert offline.status_code == 503
                socket_url = f"ws://127.0.0.1:{port}/device/v4"
                async with connect(socket_url, proxy=None) as sock:
                    old = SimulatedPeer(sock, features=("invoke.v1", "files"), on_invoke=fs.answer)
                    await old.start(DEVICE, key)
                    try:
                        blocked = await owner.get(FILES + "/stat", params=query)
                        assert blocked.status_code == 409 and not old.invokes
                    finally:
                        await old.close()
                new_folder = {"path": "/work/new", "confirm": True}
                async with connect(socket_url, proxy=None) as sock:
                    earlier = SimulatedPeer(
                        sock, features=("invoke.v1", "files.v2"), on_invoke=fs.answer
                    )
                    await earlier.start(DEVICE, key)
                    try:
                        blocked = await owner.post(
                            FILES + "/folder", json=new_folder, headers=headers
                        )
                        assert blocked.status_code == 409 and not earlier.invokes
                        reason = blocked.json()["error"]["details"]["reason"]
                        assert reason == "files.mkdir.v1"
                    finally:
                        await earlier.close()
                async with connect(socket_url, proxy=None) as sock:
                    peer = SimulatedPeer(
                        sock,
                        features=("invoke.v1", "files.v2", "files.mkdir.v1"),
                        on_invoke=fs.answer,
                    )
                    await peer.start(DEVICE, key)
                    try:
                        assert "files.v2" in peer.granted
                        listing = await owner.get(FILES, params={"path": "/work", "limit": 1})
                        assert listing.json()["next_cursor"] == "notes.txt"
                        assert listing.headers["x-mantle-trust"] == "untrusted"
                        stat = await owner.get(FILES + "/stat", params={**query, "hash": True})
                        assert stat.json()["content_hash"] == fs.hash()
                        got = await owner.get(FILES + "/content", params={**query, "offset": 1})
                        assert (
                            got.content == fs.content[1:] and got.headers["x-file-version"] == "1:1"
                        )
                        assert got.headers["content-disposition"] == "attachment"
                        assert peer.invokes[-1].args["version"] == "1:1"
                        whole = await owner.get(FILES + "/download", params=query)
                        assert whole.status_code == 200 and whole.content == fs.content
                        assert whole.headers["content-length"] == str(len(fs.content))
                        assert whole.headers["content-type"] == "application/octet-stream"
                        assert "notes.txt" in whole.headers["content-disposition"]
                        tail = await owner.get(
                            FILES + "/download", params=query, headers={"Range": "bytes=-4"}
                        )
                        assert (tail.status_code, tail.content) == (206, b"tail")
                        size = len(fs.content)
                        assert (
                            tail.headers["content-range"] == f"bytes {size - 4}-{size - 1}/{size}"
                        )
                        moved = await owner.get(
                            FILES + "/download",
                            params=query,
                            headers={"Range": "bytes=1-2", "If-Range": '"9:9"'},
                        )
                        assert moved.status_code == 200 and len(moved.content) == size
                        beyond = await owner.get(
                            FILES + "/download", params=query, headers={"Range": f"bytes={size}-"}
                        )
                        assert beyond.status_code == 416
                        closed = await owner.get(
                            FILES + "/download", params={"path": "/work/denied"}
                        )
                        assert closed.status_code == 404
                        bad = await owner.get(
                            FILES + "/content", params={**query, "length": MAX_CONTENT + 1}
                        )
                        assert bad.status_code == 422
                        hidden = await owner.get(
                            FILES + "/content", params={"path": "/work/denied"}
                        )
                        assert hidden.status_code == 404 and "diagnostic" not in hidden.text
                        locked = await owner.get(FILES, params={"path": "/work/locked"})
                        assert locked.status_code == 404
                        assert locked.json()["error"]["details"] == {"reason": "denied"}
                        match = await owner.post(FILES + "/search", json=search, headers=headers)
                        assert match.json()["matches"][0]["path"] == PATH
                        missing = await owner.post(FILES + "/search", json=search)
                        assert missing.status_code == 403
                        for endpoint, params in [
                            ("", {"limit": 1001}),
                            ("/stat", {"path": "/work/../note"}),
                            ("/content", {"offset": -1}),
                        ]:
                            invalid = await owner.get(FILES + endpoint, params={**query, **params})
                            assert invalid.status_code == 422
                        silent = await owner.post(
                            FILES + "/folder", json={"path": "/work/new"}, headers=headers
                        )
                        assert silent.status_code == 403 and not fs.folders
                        for path in ("relative", "/work/../new"):
                            bad = await owner.post(
                                FILES + "/folder",
                                json={"path": path, "confirm": True},
                                headers=headers,
                            )
                            assert bad.status_code == 422
                        made = await owner.post(FILES + "/folder", json=new_folder, headers=headers)
                        assert made.status_code == 201 and made.json() == {"path": "/work/new"}
                        again = await owner.post(
                            FILES + "/folder", json=new_folder, headers=headers
                        )
                        assert again.status_code == 409 and "sensitive" not in again.text
                        assert again.json()["error"]["code"] == "already_exists"
                        unconfirmed = await owner.put(
                            FILES + "/content", params=save, headers=headers, content=b"x"
                        )
                        assert (
                            unconfirmed.status_code == 403
                            and unconfirmed.json()["error"]["code"] == "approval_required"
                        )
                        confirm = {**headers, "X-Mantle-Confirm": "files.write"}
                        too_big = await owner.put(
                            FILES + "/content",
                            params=save,
                            headers=confirm,
                            content=b"x" * (MAX_CONTENT + 1),
                        )
                        assert too_big.status_code == 413
                        new = b"y" * (CHUNK + 5)
                        saved = await owner.put(
                            FILES + "/content", params=save, headers=confirm, content=new
                        )
                        assert saved.status_code == 200, saved.text
                        assert fs.content == new and saved.json()["content_hash"] == fs.hash()
                        assert [v.args["mode"] for v in peer.invokes[-3:]] == [
                            "stage",
                            "stage",
                            "commit",
                        ]
                        stale = await owner.put(
                            FILES + "/content", params=save, headers=confirm, content=b"stale"
                        )
                        assert (
                            stale.status_code == 409
                            and stale.json()["error"]["code"] == "version_conflict"
                        )
                        assert (
                            "sensitive" not in stale.text
                            and peer.invokes[-1].args["mode"] == "abort"
                        )
                        assert fs.content == new
                        step = await owner.post(
                            "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
                        )
                        assert step.status_code == 204
                        headers = {CSRF_HEADER: step.headers[CSRF_HEADER]}
                        token = await owner.post(
                            "/v1/tokens",
                            headers=headers,
                            json={
                                "name": "read only",
                                "expires_at": (clock.now() + timedelta(days=1)).isoformat(),
                                "grants": [
                                    {
                                        "scope_pattern": f"user:{OWNER.user_id}",
                                        "ops": ["files.read"],
                                    }
                                ],
                            },
                        )
                        assert token.status_code == 201
                        pat = {"Authorization": "Bearer " + token.json()["token"]}
                        read = await unknown.get(FILES + "/stat", params=query, headers=pat)
                        assert read.status_code == 200
                        denied = await unknown.put(
                            FILES + "/content",
                            params=save,
                            headers={**pat, "X-Mantle-Confirm": "files.write"},
                            content=b"bad",
                        )
                        assert denied.status_code == 403
                        invite = await owner.post(
                            ROOT + "/invitations",
                            headers=headers,
                            json={
                                "permissions": {"files.read": ["/work"]},
                                "requires_confirmation": False,
                            },
                        )
                        assert invite.status_code == 201
                        claim = await guest.post(
                            "/v1/invitations/redeem",
                            headers=other,
                            json={"code": invite.json()["code"]},
                        )
                        assert claim.json()["status"] == "active"
                        shared = await guest.get(FILES + "/stat", params=query)
                        assert (
                            shared.status_code == 200
                            and peer.invokes[-1].args["allowed_root"] == "/work"
                        )
                        outside = await guest.get(
                            FILES + "/stat", params={"path": "/work-other/notes.txt"}
                        )
                        assert outside.status_code == 404
                        denied = await guest.put(
                            FILES + "/content",
                            params=save,
                            headers={**other, "X-Mantle-Confirm": "files.write"},
                            content=b"bad",
                        )
                        assert denied.status_code == 404
                        denied = await guest.post(
                            FILES + "/folder",
                            json={"path": "/work/guest", "confirm": True},
                            headers=other,
                        )
                        assert denied.status_code == 404 and fs.folders == ["/work/new"]
                        grant_url = "/v1/grants/" + claim.json()["id"]
                        edit = await owner.patch(
                            grant_url,
                            headers=headers,
                            json={
                                "permissions": {
                                    "device.view": True,
                                    "files.read": ["/work"],
                                    "files.write": ["/work"],
                                }
                            },
                        )
                        assert edit.status_code == 200
                        shared_content = b"shared edit"
                        guest_save = await guest.put(
                            FILES + "/content",
                            params={**query, "base_hash": fs.hash()},
                            headers={**other, "X-Mantle-Confirm": "files.write"},
                            content=shared_content,
                        )
                        assert guest_save.status_code == 200 and fs.content == shared_content
                        assert all(v.args["allowed_root"] == "/work" for v in peer.invokes[-2:])
                        # A shared path remains subject to current grants, explicit consent and hash checks.
                        comment_query = {
                            "target": f"device:{DEVICE}",
                            "path": PATH,
                            "version": "1:1",
                        }
                        note = {
                            "target": {
                                "device_id": str(DEVICE),
                                "path": PATH,
                                "content_hash": fs.hash(),
                            },
                            "body": "more precise",
                            "replacement": "updated",
                            "anchor": {"kind": "text", "start": 0, "quote": "shared"},
                        }
                        post_headers = {**other, "Idempotency-Key": "create-device-comment"}
                        created = await guest.post("/v1/comments", headers=post_headers, json=note)
                        assert created.status_code == 201
                        comment_id = created.json()["id"]
                        accept = f"/v1/comments/{comment_id}/accept"
                        page = await guest.get("/v1/comments", params=comment_query)
                        assert page.status_code == 200 and page.json()["items"][0]["can_accept"]
                        assert (await owner.get("/v1/comments", params=comment_query)).json()[
                            "items"
                        ] == []
                        change = {"version": 1, "start": 0, "revision": fs.hash()}
                        assert (
                            await guest.post(accept, headers=other, json=change)
                        ).status_code == 403
                        assert fs.content == shared_content
                        consent = {**other, "X-Mantle-Confirm": "files.write"}
                        fs.content = b"conflicting edit"
                        assert (
                            await guest.post(accept, headers=consent, json=change)
                        ).status_code == 409
                        assert fs.content == b"conflicting edit"
                        fs.content = shared_content
                        # Lose the database transaction after the device has already
                        # acknowledged an atomic replacement. A new request must reconcile.
                        confirmed = {**consent, "Idempotency-Key": "apply-device-change"}

                        # A process can exit with bytes on the device. The same key and
                        # transfer must first clear that staging area, then start at zero.
                        attempts = []

                        async def lose_staged(self, path, digest, content, transfer, *, restart):
                            assert not restart
                            attempts.append(str(transfer))
                            fs.staged.extend(b"partial")
                            raise StorageUnavailable

                        with monkeypatch.context() as patch:
                            patch.setattr(DeviceFileService, "write", lose_staged)
                            stopped = await asyncio.wait_for(
                                guest.post(accept, headers=confirmed, json=change), 10
                            )
                        assert stopped.status_code == 503 and fs.content == shared_content
                        different = await guest.post(
                            accept, headers=confirmed, json={**change, "start": 1}
                        )
                        assert different.status_code == 422

                        async def fail_after_write(self, row, event):
                            assert row.status == "accepted" and fs.content == b"updated edit"
                            raise StorageUnavailable

                        with monkeypatch.context() as patch:
                            patch.setattr(PostgresLibraryUnit, "save_comment", fail_after_write)
                            lost = await guest.post(accept, headers=confirmed, json=change)
                        assert lost.status_code == 503
                        assert [
                            v.args["mode"]
                            for v in peer.invokes
                            if v.op == "files.write" and v.args.get("transfer_id") == attempts[0]
                        ] == ["abort", "stage", "commit"]
                        writes = sum(v.op == "files.write" for v in peer.invokes)
                        page = await guest.get("/v1/comments", params=comment_query)
                        assert page.json()["items"][0]["reconcile"]
                        assert (
                            await guest.post(
                                f"/v1/comments/{comment_id}/reject",
                                headers=other,
                                json={"version": 1},
                            )
                        ).status_code == 409
                        result = await guest.post(accept, headers=confirmed, json=change)
                        assert sum(v.op == "files.write" for v in peer.invokes) == writes
                        replay = await guest.post("/v1/comments", headers=post_headers, json=note)
                        assert replay.status_code == 201 and replay.json() == created.json()
                        assert replay.headers["Idempotent-Replayed"] == "true"
                        assert result.status_code == 200 and result.json()["status"] == "accepted"
                        shared_content = b"updated edit"
                        assert fs.content == shared_content
                        assert all(v.args["allowed_root"] == "/work" for v in peer.invokes[-2:])
                        fs.read_started.clear()
                        fs.resume.clear()
                        pending = asyncio.create_task(guest.get(FILES + "/content", params=query))
                        try:
                            await asyncio.wait_for(fs.read_started.wait(), 5)
                            revoked = await owner.post(grant_url + "/revoke", headers=headers)
                            assert revoked.status_code == 204
                        finally:
                            fs.resume.set()
                        canceled = await asyncio.wait_for(pending, 5)
                        assert (
                            canceled.status_code == 404 and shared_content not in canceled.content
                        )
                        replay = await guest.post(accept, headers=confirmed, json=change)
                        assert (
                            replay.headers["Idempotent-Replayed"] == "true"
                            and replay.json() == result.json()
                        )
                        gone = await guest.get(FILES + "/stat", params=query)
                        assert gone.status_code == 404
                        assert (
                            await guest.get("/v1/comments", params=comment_query)
                        ).status_code == 404
                        forbidden = await guest.delete(
                            f"/v1/comments/{comment_id}?version=2", headers=other
                        )
                        assert forbidden.status_code == 404
                    finally:
                        await peer.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(runner, 15)
