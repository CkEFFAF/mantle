"""Exercise actual HTTP and job boundaries with an ephemeral, offline editor."""

import json
import struct
from base64 import b64encode
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from httpx2 import AsyncClient
from test_office import PDF, SOURCE
from test_realtime_socket import ORIGIN, PASSWORD, USERS, _gateway, _login_users
from test_realtime_socket import users as users

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.files.office import Office
from mantle.files.office_preview import convert
from mantle.files.office_proof import Discovery
from mantle.files.service import Library
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.library import PostgresLibraryStore
from mantle.worker import library_worker

EDITOR = "https://office.example.test"


def _discovery(private):
    modulus = b64encode(private.public_key().public_numbers().n.to_bytes(256, "big")).decode()
    return Discovery.parse(
        (
            '<wopi-discovery><net-zone name="external-https"><app name="writer">'
            f'<action name="edit" ext="docx" urlsrc="{EDITOR}/browser/123/cool.html?" />'
            f'<action name="view" ext="docx" urlsrc="{EDITOR}/browser/123/cool.html?readonly=1" />'
            f'</app></net-zone><proof-key modulus="{modulus}" exponent="AQAB" /></wopi-discovery>'
        ).encode()
    )


def _signed(private, token, path, now):
    ticks = int((now.timestamp() + 62135596800) * 10_000_000)
    fields = [token.encode(), (ORIGIN + path).upper().encode(), struct.pack(">Q", ticks)]
    data = b"".join(struct.pack(">I", len(field)) + field for field in fields)
    proof = private.sign(data, padding.PKCS1v15(), hashes.SHA256())
    return {"X-WOPI-Proof": b64encode(proof).decode(), "X-WOPI-TimeStamp": str(ticks)}


@pytest.mark.integration
async def test_office_end_to_end(migrated_database, users, tmp_path, monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    async def discovery(editor):
        assert editor == EDITOR
        return _discovery(private)

    monkeypatch.setattr("mantle.files.office_proof.fetch", discovery)

    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True, office=True) as server,
    ):
        base, app = server
        owner, other = await _login_users(migrated_database, server, http)
        stepped = await http.post(
            base + "/v1/auth/step-up",
            json={"password": PASSWORD},
            headers={"Cookie": owner.cookie, CSRF_HEADER: owner.csrf},
        )
        assert stepped.status_code == 204
        owner.csrf = stepped.headers[CSRF_HEADER]
        cookies = stepped.headers.get_list("set-cookie")
        if cookies:
            owner.cookie = "; ".join(value.split(";", 1)[0] for value in cookies)
        headers = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        stranger = {"Cookie": other.cookie, CSRF_HEADER: other.csrf}
        state = app.state
        database = await state.databases.get()
        user = next(iter(USERS))
        clock = state.library_clock
        lib = Library(
            PostgresLibraryStore(database, clock),
            state.library_objects,
            state.library_staging,
            TenantContext(user),
            clock,
            state.library_ids,
            state.library_quota,
        )
        upload = await lib.begin(f"user:{user}", "report.docx", len(SOURCE))
        await lib.part(upload.id, 1, SOURCE)
        item = await lib.publish(upload.id, await lib.prepare(upload.id))
        path = base + f"/v1/library/{item.id}/office"
        body = {"version": str(item.current_version_id), "mode": "edit"}
        info = f"/wopi/files/{item.id}"
        assert (await http.get(base + "/v1/office")).status_code == 401
        assert (await http.get(base + "/v1/office", headers=headers)).json() == {
            "editor": True,
            "preview": True,
        }
        issued = await owner.post(
            "/v1/tokens",
            {
                "name": "Library",
                "expires_at": (clock.now() + timedelta(minutes=10)).isoformat(),
                "grants": [
                    {"scope_pattern": f"user:{user}", "ops": ["library.read", "library.write"]}
                ],
            },
        )
        pat = {"Authorization": "Bearer " + issued["token"]}
        assert (
            await http.get(base + f"/v1/library/{item.id}/content", headers=pat)
        ).status_code == 200
        for endpoint, payload in ((path, body), (path + "/preview", {"version": body["version"]})):
            assert (await http.post(endpoint, json=payload, headers=pat)).status_code == 401
        assert (await http.post(path, json=body)).status_code == 401
        assert (
            await http.post(path, json=body, headers={"Cookie": owner.cookie})
        ).status_code == 403
        assert (await http.post(path, json=body, headers=stranger)).status_code == 404
        assert (
            await http.post(path, json={**body, "mode": "other"}, headers=headers)
        ).status_code == 422
        assert (
            await http.post(path, json={**body, "version": str(user)}, headers=headers)
        ).status_code == 409
        launch = await http.post(path, json=body, headers=headers)
        assert launch.status_code == 200 and "no-store" in launch.headers["cache-control"]
        data = launch.json()
        token = data["access_token"]
        assert token not in data["action"] and data["action"].startswith(EDITOR + "/browser/")
        assert parse_qs(urlsplit(data["action"]).query) == {"WOPISrc": [ORIGIN + info]}
        assert 0 < data["access_token_ttl"] - clock.now().timestamp() * 1000 <= 1800000
        assert (await http.get(base + info, headers=headers)).status_code == 401
        query = "?access_token=" + token
        assert (await http.get(base + info + query)).status_code == 500
        assert (await http.get(base + info + query + "&access_token=" + token)).status_code == 401
        assert (await http.get(base + f"/wopi/files/{user}" + query)).status_code == 401

        async def callback(
            action=None, *, lock=None, content=None, read=False, extra=None, access=token
        ):
            url = (
                info
                + ("/contents" if content is not None or read else "")
                + "?access_token="
                + access
            )
            signed = _signed(private, access, url, clock.now())
            if lock:
                signed["X-WOPI-Lock"] = lock
            if action:
                signed["X-WOPI-Override"] = action
            return await http.request(
                "POST" if action else "GET",
                base + url,
                headers={**signed, **(extra or {})},
                content=content,
            )

        read_only = await http.post(path, json={**body, "mode": "view"}, headers=headers)
        view = read_only.json()["access_token"]
        assert (await callback(access=view)).json()["ReadOnly"]
        assert (await callback("LOCK", lock="v", access=view)).status_code == 401
        policy = await PostgresInstanceAdmin(database).registration_policy()

        async def require_mfa(self):
            return replace(policy, mfa_required="all")

        with monkeypatch.context() as patched:
            patched.setattr(PostgresInstanceAdmin, "registration_policy", require_mfa)
            assert (await callback()).status_code == 401
            assert (await callback("LOCK", lock="denied")).status_code == 401

        initial = await callback()
        assert initial.json()["Version"] == body["version"]
        timings = []
        for _ in range(20):
            start = perf_counter()
            response = await callback()
            timings.append((perf_counter() - start) * 1000)
            assert response.status_code == 200
        budget = json.loads(
            (Path(__file__).resolve().parents[2] / "bench/budgets.json").read_text("utf8")
        )
        assert sorted(timings)[18] < budget["office"]["check_file_info_p95_ms"]
        assert (await callback(read=True)).content == SOURCE
        assert (await callback(read=True, extra={"X-WOPI-MaxExpectedSize": "1"})).status_code == 412
        assert (await callback("LOCK")).status_code == 400
        assert (await callback("PUT", content=SOURCE)).status_code == 409
        assert (await callback("LOCK", lock="edit")).status_code == 200
        assert (await callback("GET_LOCK")).headers["X-WOPI-Lock"] == "edit"
        assert (await callback("REFRESH_LOCK", lock="edit")).status_code == 200
        denied = await callback("PUT", lock="wrong", content=SOURCE)
        assert denied.status_code == 409 and denied.headers["X-WOPI-Lock"] == "edit"
        assert (await callback("PUT", lock="edit", content=b"bad")).status_code == 400
        assert (await callback("PUT_RELATIVE", lock="edit")).status_code == 501
        saved = await callback("PUT", lock="edit", content=SOURCE + b"new")
        assert saved.status_code == 200
        assert saved.headers["X-WOPI-ItemVersion"] != body["version"]
        assert (await callback(read=True)).content == SOURCE + b"new"
        assert (await callback("UNLOCK", lock="edit")).status_code == 200

        target = path + "/preview"
        version = {"version": body["version"]}
        assert (await http.post(target, headers=stranger, json=version)).status_code == 404
        queued = await http.post(target, headers=headers, json=version)
        assert queued.status_code == 202 and queued.json()["state"] == "pending"
        assert (
            await http.get(target + "/content", params=version, headers=headers)
        ).status_code == 404

        async def fake(data, ext):
            assert data == SOURCE and ext == "docx"
            return PDF

        async def offline(*args):
            await convert(*args, converter=fake)

        monkeypatch.setattr("mantle.worker.convert", offline)
        worker = library_worker(
            database,
            Settings(storage_path=tmp_path / "objects", office_preview_enabled=True),
            clock,
        )
        for _ in range(10):
            if not await worker.run_once():
                break
        result = await http.get(target, headers=headers, params=version)
        assert result.json() == {"state": "ready", "size": len(PDF)}
        for endpoint in (target, target + "/content"):
            assert (await http.get(endpoint, params=version)).status_code == 401
            assert (await http.get(endpoint, headers=stranger, params=version)).status_code == 404
        ranged = await http.get(
            target + "/content", headers={**headers, "Range": "bytes=0-4"}, params=version
        )
        assert ranged.status_code == 206 and ranged.content == b"%PDF-"
        assert (
            ranged.headers["content-type"] == "application/pdf"
            and "no-store" in ranged.headers["cache-control"]
        )
        assert (await callback("LOCK", lock="last")).status_code == 200
        stage = Office.stage

        async def revoke_after_staging(self, content):
            digest = await stage(self, content)
            logged_out = await http.post(base + "/v1/auth/logout", headers=headers)
            assert logged_out.status_code == 204
            return digest

        monkeypatch.setattr(Office, "stage", revoke_after_staging)
        late = await callback("PUT", lock="last", content=SOURCE + b"late")
        assert late.status_code == 401
        assert len(await lib.versions(item.id)) == 2
        assert (await callback()).status_code == 401
        assert (await callback("LOCK", lock="stale")).status_code == 401
