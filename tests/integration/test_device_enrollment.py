"""Exercise browser approval and device enrollment through the real gateway."""

import asyncio
import logging
from base64 import b64encode
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca, load_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.auth_protocol import UserRecord
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog

OWNER = UUID(int=1401)
OTHER = UUID(int=1402)
ORIGIN = "https://mantle.example.test"
ENDPOINT = "wss://device.example.test:8443/device/v4"
TOKENS = "/v1/devices/enrollment-tokens"
ENROLL = "/v1/devices/enroll"


@pytest.mark.integration
async def test_http_device_enrollment(
    migrated_database: DatabaseUrls, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    secret_dir = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    init_secrets(secret_dir)
    init_device_ca(secret_dir, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secret_dir,
            features=frozenset({"m1"}),
            public_url=ORIGIN,
            device_endpoint=ENDPOINT,
            device_auth="challenge",
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.device_clock = clock
    password = "synthetic birch valley beside clear waters"
    transport = ASGITransport(app=app, client=("192.0.2.114", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=ORIGIN, transport=transport) as browser,
            AsyncClient(base_url=ORIGIN, transport=transport) as device,
            asyncio.timeout(20),
        ):
            while (db := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            auth = PostgresAuthStore(db)
            user = "b04_fixture"
            email = "owner@b04.example.test"
            digest = await app.state.password_hasher.hash_new(password, username=user, email=email)
            await auth.create_user(UserRecord(OWNER, user, email, digest, "active", clock.now()))
            await auth.create_user(
                UserRecord(
                    OTHER, "b04_other", "other@b04.example.test", digest, "active", clock.now()
                )
            )
            assert (await browser.post(TOKENS, json={})).status_code == 401
            signed_in = await browser.post(
                "/v1/auth/login", json={"login": user, "password": password}
            )
            assert signed_in.status_code == 200
            headers = {CSRF_HEADER: signed_in.json()["csrf_token"]}
            stale = await browser.post(TOKENS, json={}, headers=headers)
            assert stale.status_code == 401 and stale.json()["error"]["code"] == "step_up_required"
            stepped = await browser.post(
                "/v1/auth/step-up", json={"password": password}, headers=headers
            )
            assert stepped.status_code == 204
            headers = {CSRF_HEADER: stepped.headers[CSRF_HEADER]}
            assert (await browser.post(TOKENS, json={})).status_code == 403
            assert (
                await browser.post(TOKENS, json={"ttl_minutes": 14}, headers=headers)
            ).status_code == 422

            body = {"name": "Studio workstation", "labels": ["studio"]}
            issue_headers = {**headers, "Idempotency-Key": "b04-token-fixture"}
            created = await browser.post(TOKENS, json=body, headers=issue_headers)
            assert created.status_code == 201 and created.headers["Cache-Control"] == "no-store"
            issued = created.json()
            token = issued["token"]
            assert (
                issued["qr_payload"] == issued["link"] == f"{ORIGIN}/devices/enroll#token={token}"
            )
            assert set(issued["commands"]) == {"linux", "macos", "windows"}
            assert all(token in value for value in issued["commands"].values())
            replayed = await browser.post(TOKENS, json=body, headers=issue_headers)
            assert replayed.status_code == 201 and replayed.headers["idempotent-replayed"] == "true"
            assert replayed.json()["secret_shown"] is True
            for sensitive in ("token", "link", "qr_payload", "commands"):
                assert replayed.json()[sensitive] is None

            key = Ed25519PrivateKey.generate()
            request = (
                x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)
            )
            draft = {
                "token": token,
                "public_key": b64encode(key.public_key().public_bytes_raw()).decode("ascii"),
                "csr": request.public_bytes(Encoding.PEM).decode("ascii"),
                "inventory": {"system": {"family": "linux", "architecture": "x86_64"}},
                "excluded": ["network"],
                "client_version": "0.1.0",
                "protocol_versions": [4],
            }
            for invalid in (
                {"public_key": b64encode(b"x" * 32).decode("ascii")},
                {"excluded": ["system"]},
                {"protocol_versions": [3]},
            ):
                denied = await device.post(ENROLL, json={**draft, **invalid})
                assert (
                    denied.status_code == 422
                    and denied.json()["error"]["code"] == "validation_failed"
                )

            key_header = {"Idempotency-Key": str(UUID(int=1440))}
            completed = await device.post(ENROLL, json=draft, headers=key_header)
            assert completed.status_code == 201 and completed.headers["Cache-Control"] == "no-store"
            certificate = completed.json()
            cert = x509.load_pem_x509_certificate(certificate["certificate_pem"].encode("ascii"))
            authority = load_device_ca(secret_dir, clock)
            assert completed.json()["ca_pem"] == authority.ca_pem.decode("ascii")
            assert certificate["device_endpoint"] == ENDPOINT
            identity = authority.identify(cert)
            assert (
                identity.owner_id == OWNER and str(identity.device_id) == certificate["device_id"]
            )
            assert identity.public_key == key.public_key().public_bytes_raw()
            registry = PostgresDeviceRegistry(db, PostgresEventLog(db, clock))
            saved = await registry.get(TenantContext(OWNER), identity.device_id)
            assert saved is not None and saved.inventory == draft["inventory"]
            assert saved.excluded == ("network",) and saved.name == "Studio workstation"
            owner = await registry.identity(identity.device_id)
            assert owner is not None
            identity.require_current(owner.registration, clock.now())
            devices = "/v1/devices"
            detail = f"{devices}/{identity.device_id}"
            for path in (
                devices,
                detail,
                detail + "/inventory",
                detail + "/capabilities",
                detail + "/events",
            ):
                assert (await device.get(path)).status_code == 401
                assert (await browser.get(path)).status_code == 200
            assert (await browser.get(devices)).json()["items"][0]["id"] == str(identity.device_id)
            assert (await browser.get(detail + "/inventory")).json()["data"] == draft["inventory"]
            assert "public_key" not in (await browser.get(detail)).json()
            assert (await browser.patch(detail, json={"name": "New name"})).status_code == 403
            renamed = await browser.patch(
                detail, headers=headers, json={"name": "New name", "labels": []}
            )
            assert renamed.status_code == 200 and renamed.json()["name"] == "New name"
            listed_events = (await browser.get(detail + "/events?limit=1")).json()
            assert listed_events["items"][0]["type"] == "device.enrolled"
            cursor = listed_events["next_cursor"]
            assert cursor is not None
            remaining_events = await browser.get(detail + "/events", params={"after": cursor})
            assert [event["type"] for event in remaining_events.json()["items"]] == [
                "device.updated"
            ]
            async with AsyncClient(base_url=ORIGIN, transport=transport) as unauthorized:
                other_login = await unauthorized.post(
                    "/v1/auth/login", json={"login": "b04_other", "password": password}
                )
                assert other_login.status_code == 200
                assert (await unauthorized.get(devices)).json()["items"] == []
                for path in (
                    detail,
                    detail + "/inventory",
                    detail + "/capabilities",
                    detail + "/events",
                ):
                    assert (await unauthorized.get(path)).status_code == 404
                foreign = await unauthorized.patch(
                    detail,
                    json={"name": "Wrong account"},
                    headers={CSRF_HEADER: other_login.json()["csrf_token"]},
                )
                assert foreign.status_code == 404
            repeated = await device.post(ENROLL, json=draft, headers=key_header)
            assert (
                repeated.json() == certificate and repeated.headers["idempotent-replayed"] == "true"
            )
            used = await device.post(ENROLL, json=draft)
            invented = await device.post(ENROLL, json={**draft, "token": "mtl_enroll_" + "a" * 43})
            expiring = await browser.post(TOKENS, json={}, headers=headers)
            assert expiring.status_code == 201
            clock.advance(timedelta(minutes=15))
            expired = await device.post(ENROLL, json={**draft, "token": expiring.json()["token"]})
            for rejected in (used, invented, expired):
                assert rejected.status_code == 404
                assert rejected.json()["error"]["code"] == "not_found"
                assert rejected.json()["error"]["message"] == "Enrollment token is unavailable"

            with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
                stored = conn.execute(
                    "SELECT token_hash, device_id FROM public.device_enrollment_tokens WHERE id = %s",
                    (UUID(issued["id"]),),
                ).fetchone()
                assert stored == (sha256(token.encode("ascii")).digest(), identity.device_id)
            assert token not in caplog.text and password not in caplog.text
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM auth.users WHERE id IN (%s, %s)", (OWNER, OTHER))
            conn.execute("DELETE FROM public.events WHERE owner_id IN (%s, %s)", (OWNER, OTHER))
