"""Exercise the browser-to-target handoff with the real gateway and PostgreSQL."""

import asyncio
from base64 import b64encode
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ResultPayload
from pydantic import SecretStr
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database


@pytest.mark.integration
async def test_owner_prepares_restricted_relay_and_enrolls_a_new_device(
    migrated_database: DatabaseUrls,
    registry_db: Database,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    origin = "https://relay.example.test"
    secrets = tmp_path / "keys"
    await _seed(registry_db, secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m6"}),
            public_url=origin,
            device_endpoint="wss://relay.example.test/device/v4",
            device_auth="challenge",
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.236", 12345))
    root = f"/v1/devices/{DEVICE}/links"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as browser,
        AsyncClient(base_url=origin, transport=transport) as outsider,
        AsyncClient(base_url=origin, transport=transport) as target,
        asyncio.timeout(25),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)
        password = "fictional green spider climbing a ladder"

        async def login(client, ctx, url):
            user = await auth.user_by_id(ctx.user_id)
            assert user
            digest = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            signed = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            headers = {CSRF_HEADER: signed.json()["csrf_token"]}
            assert (await client.post(url, headers=headers)).status_code == 401
            renewed = await client.post(
                "/v1/auth/step-up", headers=headers, json={"password": password}
            )
            assert renewed.status_code == 204
            return {CSRF_HEADER: renewed.headers[CSRF_HEADER]}

        url = root + "/" + str(UUID(int=1)) + "/enrollment"
        assert (await browser.post(url)).status_code == 401
        alice = await login(browser, OWNER, url)
        bob = await login(outsider, OTHER, url)
        created = await browser.post(root, headers=alice, json={"alias": "gpu2"})
        assert created.status_code == 201
        link = created.json()["id"]
        url = root + "/" + link + "/enrollment"
        assert (await browser.post(url)).status_code == 403
        assert (await outsider.post(url, headers=bob)).status_code == 404
        assert (await browser.post(url, headers=alice)).status_code == 503

        previous = app.state.device_links
        links = Mock()
        links.online.return_value = frozenset({"invoke.v1", "relay.v1"})
        links.invoke = AsyncMock()
        app.state.device_links = links
        try:
            assert (await browser.post(url, headers=alice)).status_code == 503
            links.invoke.assert_not_called()
            links.online.return_value = frozenset({"invoke.v1", "relay.v1", "relay.enroll.v1"})
            links.invoke.return_value = ResultPayload.model_validate(
                {"ok": False, "error": {"code": "forbidden", "message": "not allowed"}}
            )
            assert (await browser.post(url, headers=alice)).status_code == 403
            links.invoke.return_value = ResultPayload(ok=True, data={"port": True})
            assert (await browser.post(url, headers=alice)).status_code == 503
            links.invoke.return_value = ResultPayload(ok=True, data={"port": 16443})
            result = await browser.post(url, headers=alice)
            assert result.status_code == 201 and "no-store" in result.headers["cache-control"]
            assert result.json()["port"] == 16443 and result.json()["server"] == origin
            token = result.json()["token"]
            assert links.invoke.await_args.args == (
                OWNER.user_id,
                DEVICE,
                "relay.enroll",
                {"link": link, "alias": "gpu2"},
            )
            assert token not in str(links.invoke.await_args_list)

            key = Ed25519PrivateKey.generate()
            request = (
                x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)
            )
            body = {
                "token": token,
                "public_key": b64encode(key.public_key().public_bytes_raw()).decode(),
                "csr": request.public_bytes(Encoding.PEM).decode(),
                "inventory": {"system": {"family": "linux"}},
                "protocol_versions": [4],
                "client_version": "0.1.0",
                "name": "GPU2",
            }

            async def redeem(i, **fields):
                return await target.post(
                    "/v1/devices/enroll",
                    json={**body, **fields},
                    headers={"Idempotency-Key": str(UUID(int=i))},
                )

            assert (await redeem(201)).status_code == 404
            assert (await redeem(202, via=str(UUID(int=299)))).status_code == 404
            enrolled = await redeem(203, via=str(DEVICE))
            assert enrolled.status_code == 201
            issued = enrolled.json()
            assert issued["device_id"] != str(DEVICE)
            assert (
                x509.load_pem_x509_certificate(issued["certificate_pem"].encode())
                .public_key()
                .public_bytes_raw()
                == key.public_key().public_bytes_raw()
            )
            assert (await redeem(203, via=str(DEVICE))).json() == issued
            assert (await redeem(204, via=str(DEVICE))).status_code == 404
            assert (await browser.post(url, headers=alice)).status_code == 409
            current = await browser.get("/v1/devices/graph")
            assert current.json()["links"][0]["to_device"] == issued["device_id"]
            assert token not in current.text and token not in caplog.text
        finally:
            app.state.device_links = previous
