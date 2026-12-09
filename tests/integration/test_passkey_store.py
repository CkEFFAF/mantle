"""Passkey persistence contracts and signed browser ceremonies through the gateway."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import cbor2
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from httpx2 import ASGITransport, AsyncClient
from pydantic import JsonValue, SecretStr
from webauthn.helpers import bytes_to_base64url

from mantle.auth.fakes import RecordingMailer
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE, session_digest
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth import PostgresAuthStore, PostgresMfaStore
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryMfaStore
from mantle.substrate.auth_protocol import (
    AuthStore,
    CredentialRecord,
    PasskeyAssertion,
    PasskeyChallenge,
    PasskeyStore,
    SessionRecord,
    UserRecord,
)
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import AccountEventType, Event, EventLog

NOW = datetime(2026, 12, 9, tzinfo=UTC)
RP_ID = "mantle.example.test"
ORIGIN = f"https://{RP_ID}"
OWNER = UserRecord(UUID(int=1_130_001), "a13_owner", "a13@example.test", "fixture", "active", NOW)
OTHER = replace(OWNER, id=UUID(int=1_130_002), username="a13_other", email="a13-other@example.test")


def _clean(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a13_'")
        connection.execute("DELETE FROM auth.rate_buckets WHERE left(key, 8) = 'passkey:'")
        connection.execute("DELETE FROM auth.passkey_challenges")
        connection.execute("UPDATE admin.instance_settings SET settings = '{}', version = 1")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_passkeys(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _clean(migrated_database)
    try:
        yield migrated_database
    finally:
        _clean(migrated_database)


@pytest.fixture
async def passkey_db(clean_passkeys: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_passkeys.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    passkeys: PasskeyStore
    events: EventLog


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(NOW)
    if request.param == "postgres":
        database = request.getfixturevalue("passkey_db")
        events = PostgresEventLog(database, clock)
        return Stores(PostgresAuthStore(database), PostgresMfaStore(database, events), events)
    auth = InMemoryAuthStore()
    fake_events = InMemoryEventLog(clock)
    return Stores(
        auth, InMemoryMfaStore(auth, InMemoryInstanceAdmin(clock), fake_events), fake_events
    )


def _session(number: int, user: UserRecord = OWNER) -> SessionRecord:
    return SessionRecord(
        UUID(int=1_131_000 + number),
        user.id,
        sha256(f"session {number}".encode()).digest(),
        sha256(f"csrf {number}".encode()).digest(),
        NOW,
        NOW,
        NOW + timedelta(hours=1),
        NOW + timedelta(hours=2),
        step_up_at=NOW,
    )


def _credential(row_id: int, owner: UserRecord = OWNER) -> CredentialRecord:
    return CredentialRecord(
        UUID(int=1_132_000 + row_id),
        owner.id,
        "passkey",
        NOW,
        public_data={
            "credential_id": "sample-credential",
            "public_key": "sample-key",
            "sign_count": 0,
        },
        confirmed_at=NOW,
    )


async def test_challenge_is_bound_to_purpose_and_client_and_consumed_once(stores: Stores) -> None:
    challenge = PasskeyChallenge(
        UUID(int=1_132_001), "login", b"a" * 32, b"b" * 32, NOW + timedelta(minutes=2)
    )
    await stores.passkeys.issue_passkey_challenge(challenge, NOW)
    take = stores.passkeys.take_passkey_challenge
    assert await take(challenge.id, "enroll", challenge.binding_hash, NOW) is None
    assert await take(challenge.id, "login", b"c" * 32, NOW) is None
    assert await take(challenge.id, "login", challenge.binding_hash, challenge.expires_at) is None
    results = await asyncio.gather(
        *(take(challenge.id, "login", challenge.binding_hash, NOW) for _ in range(5))
    )
    assert results.count(challenge.challenge_hash) == 1
    assert results.count(None) == 4


async def test_only_one_account_can_claim_a_credential_id(stores: Stores) -> None:
    for number, user in enumerate((OWNER, OTHER), start=1):
        await stores.auth.create_user(user)
        await stores.auth.create_session(_session(number, user))
    results = await asyncio.gather(
        stores.passkeys.add_passkey(_session(1).id, _session(3), _credential(1), ()),
        stores.passkeys.add_passkey(
            _session(2, OTHER).id, _session(4, OTHER), _credential(2, OTHER), ()
        ),
    )
    assert sorted(results) == [("already_exists", False), ("done", True)]
    for position, user in enumerate((OWNER, OTHER)):
        updated = await stores.auth.user_by_id(user.id)
        assert updated is not None and updated.mfa_enabled == (results[position][0] == "done")
        assert len(await stores.auth.list_sessions(user.id, NOW)) == 1
    winner = OWNER if results[0][0] == "done" else OTHER
    installed = await stores.passkeys.passkey_by_external_id("sample-credential")
    assert installed is not None and installed.user_id == winner.id


async def test_signature_counter_commit_is_atomic_with_session_issuance(stores: Stores) -> None:
    await stores.auth.create_user(replace(OWNER, mfa_enabled=True))
    credential = _credential(1)
    await stores.auth.add_credential(credential)
    assertion = PasskeyAssertion(credential, 1)
    results = await asyncio.gather(
        *(stores.passkeys.finish_passkey_login(assertion, _session(n), None) for n in (1, 2))
    )
    assert sorted(result.status for result in results) == ["counter_rejected", "created"]
    saved = await stores.passkeys.passkey_by_external_id("sample-credential")
    assert saved is not None and saved.public_data["sign_count"] == 1
    assert len(await stores.auth.list_sessions(OWNER.id, NOW)) == 1
    audit = await stores.events.list(TenantContext(OWNER.id))
    assert sorted(event.type for event in audit) == [
        "credential.counter_rejected",
        "login.succeeded",
        "session.created",
    ]


@pytest.mark.integration
async def test_audit_failure_rolls_back_passkey_login(passkey_db: Database) -> None:
    class AuditFailure(RuntimeError):
        pass

    class FailingLog(PostgresEventLog):
        async def _append_account_event(
            self,
            work: DatabaseUnitOfWork,
            user_id: UUID,
            event_type: AccountEventType,
            metadata: Mapping[str, JsonValue] | None = None,
        ) -> Event:
            event = await super()._append_account_event(work, user_id, event_type, metadata)
            if event_type == "session.created":
                raise AuditFailure
            return event

    auth = PostgresAuthStore(passkey_db)
    await auth.create_user(replace(OWNER, mfa_enabled=True))
    credential = _credential(1)
    await auth.add_credential(credential)
    original = _session(1)
    await auth.create_session(original)
    events = FailingLog(passkey_db, FakeClock(NOW))
    store = PostgresMfaStore(passkey_db, events)
    with pytest.raises(AuditFailure):
        await store.finish_passkey_login(
            PasskeyAssertion(credential, 1), _session(2), original.token_hash
        )
    assert await store.passkey_by_external_id("sample-credential") == credential
    assert await auth.list_sessions(OWNER.id, NOW) == [original]
    assert await events.list(TenantContext(OWNER.id)) == []


class SoftwarePasskey:
    """Sign ordinary WebAuthn credentials with a test-only authenticator."""

    def __init__(self, name: str, *, eddsa: bool = False) -> None:
        self.id = sha256(name.encode()).digest()
        self._key = (
            ed25519.Ed25519PrivateKey.generate()
            if eddsa
            else ec.generate_private_key(ec.SECP256R1())
        )

    def _data(self, flag: int, counter: int, rp_id: str) -> bytes:
        return sha256(rp_id.encode()).digest() + bytes([flag]) + counter.to_bytes(4, "big")

    def _credential(self, response: JsonObject) -> JsonObject:
        encoded = bytes_to_base64url(self.id)
        return {"id": encoded, "rawId": encoded, "type": "public-key", "response": response}

    @staticmethod
    def _client_data(
        challenge: str, kind: str, *, origin: str = ORIGIN, cross_origin: bool = False
    ) -> bytes:
        return json.dumps(
            {
                "type": kind,
                "challenge": challenge,
                "origin": origin,
                "crossOrigin": cross_origin,
            }
        ).encode()

    def registration(self, challenge: str) -> JsonObject:
        key = self._key.public_key()
        if isinstance(key, ed25519.Ed25519PublicKey):
            public_key = {1: 1, 3: -8, -1: 6, -2: key.public_bytes_raw()}
        else:
            coordinates = key.public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
            )
            public_key = {1: 2, 3: -7, -1: 1, -2: coordinates[1:33], -3: coordinates[33:]}
        auth_data = self._data(0x45, 0, RP_ID) + bytes(16) + len(self.id).to_bytes(2, "big")
        attestation = cbor2.dumps(
            {
                "fmt": "none",
                "attStmt": {},
                "authData": auth_data + self.id + cbor2.dumps(public_key),
            }
        )
        return self._credential(
            {
                "clientDataJSON": bytes_to_base64url(
                    self._client_data(challenge, "webauthn.create")
                ),
                "attestationObject": bytes_to_base64url(attestation),
            }
        )

    def assertion(
        self,
        challenge: str,
        counter: int,
        *,
        user: UserRecord = OWNER,
        origin: str = ORIGIN,
        rp_id: str = RP_ID,
        verified: bool = True,
        cross_origin: bool = False,
    ) -> JsonObject:
        client = self._client_data(
            challenge, "webauthn.get", origin=origin, cross_origin=cross_origin
        )
        auth_data = self._data(0x05 if verified else 0x01, counter, rp_id)
        message = auth_data + sha256(client).digest()
        if isinstance(self._key, ed25519.Ed25519PrivateKey):
            signature = self._key.sign(message)
        else:
            signature = self._key.sign(message, ec.ECDSA(hashes.SHA256()))
        return self._credential(
            {
                "clientDataJSON": bytes_to_base64url(client),
                "authenticatorData": bytes_to_base64url(auth_data),
                "signature": bytes_to_base64url(signature),
                "userHandle": bytes_to_base64url(user.id.bytes),
            }
        )


@pytest.mark.integration
async def test_gateway_passkey_lifecycle(
    clean_passkeys: DatabaseUrls,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_passkeys.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            features=frozenset({"m1"}),
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            public_url=ORIGIN + ":443",
            secrets_dir=secrets,
        )
    )
    clock = FakeClock(NOW)
    mailer = RecordingMailer()
    app.state.login_clock = clock
    app.state.login_mailer = mailer
    transport = ASGITransport(app=app, client=("192.0.2.113", 12345))
    password = "synthetic once lantern birch"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=ORIGIN) as owner,
        AsyncClient(transport=transport, base_url=ORIGIN) as fresh,
        AsyncClient(transport=transport, base_url=ORIGIN) as other,
        asyncio.timeout(25),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(database)
        for user in (OWNER, OTHER):
            hashed = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.create_user(replace(user, password_hash=hashed))
        admin = PostgresInstanceAdmin(database)
        policy = await admin.registration_policy()
        assert (
            await admin.update_settings(policy.settings_version, {"mfa_required": "all"})
            is not None
        )
        assert "passkey" in (await owner.get("/v1/auth/config")).json()["mfa_methods"]
        path = "/v1/me/passkeys"
        assert (await owner.post(path + "/options")).status_code == 401
        signed_in = await owner.post(
            "/v1/auth/login", json={"login": OWNER.username, "password": password}
        )
        assert signed_in.status_code == 200
        csrf = {CSRF_HEADER: signed_in.json()["csrf_token"]}
        assert (await owner.post(path + "/options")).status_code == 403
        assert (await owner.post(path + "/options", headers=csrf)).json()["error"][
            "code"
        ] == "step_up_required"
        stepped = await owner.post("/v1/auth/step-up", json={"password": password}, headers=csrf)
        assert stepped.status_code == 204
        csrf = {CSRF_HEADER: stepped.headers[CSRF_HEADER]}
        old_cookie = owner.cookies[SESSION_COOKIE]

        keys = [
            SoftwarePasskey("account primary"),
            SoftwarePasskey("account secondary", eddsa=True),
        ]
        ids = []
        for number, key in enumerate(keys):
            started = await owner.post(path + "/options", headers=csrf)
            assert started.status_code == 200 and started.headers["Cache-Control"] == "no-store"
            payload = started.json()
            options = payload["public_key"]
            assert options["rp"]["id"] == RP_ID and options["user"]["id"] == bytes_to_base64url(
                OWNER.id.bytes
            )
            assert [algorithm["alg"] for algorithm in options["pubKeyCredParams"]] == [-7, -8]
            body = {
                "challenge_id": payload["challenge_id"],
                "credential": key.registration(options["challenge"]),
            }
            enrolled = await owner.post(path, headers=csrf, json=body)
            assert enrolled.status_code == 201 and enrolled.headers["Cache-Control"] == "no-store"
            result = enrolled.json()
            if number == 0:
                recovery_codes = result["recovery_codes"]
                assert len(recovery_codes) == 10
                assert (
                    await owner.delete(
                        path + "/" + result["id"], headers={CSRF_HEADER: result["csrf_token"]}
                    )
                ).status_code == 403
            else:
                assert "recovery_codes" not in result
            ids.append(result["id"])
            csrf = {CSRF_HEADER: result["csrf_token"]}
            assert (await owner.post(path, headers=csrf, json=body)).status_code == 422
        assert (await owner.get("/v1/me")).json()["mfa_enabled"] is True
        stale = await auth.session_by_token_hash(session_digest(old_cookie))
        assert stale is not None and stale.revoked_at == NOW

        async def options_for(client: AsyncClient) -> dict:
            response = await client.post("/v1/auth/passkey/options")
            assert response.status_code == 200
            payload = response.json()
            assert payload["public_key"]["userVerification"] == "required"
            assert not payload["public_key"].get("allowCredentials")
            return payload

        def proof(options: dict, key: SoftwarePasskey, count: int, **changes: object) -> dict:
            return {
                "challenge_id": options["challenge_id"],
                "credential": key.assertion(options["public_key"]["challenge"], count, **changes),
            }

        login = "/v1/auth/passkey/login"
        good = proof(await options_for(fresh), keys[0], 5)
        assert (await other.post(login, json=good)).status_code == 401
        successful = await fresh.post(login, json=good)
        assert successful.status_code == 200 and successful.json()["mfa_required"] is False
        assert successful.headers["Cache-Control"] == "no-store"
        assert (await fresh.get("/v1/me")).json()["user_id"] == str(OWNER.id)
        assert (await fresh.post(login, json=good)).status_code == 401

        for wrong in (
            {"origin": "https://other.example.test"},
            {"rp_id": "other.example.test"},
            {"verified": False},
            {"cross_origin": True},
            {"user": OTHER},
        ):
            assert (
                await fresh.post(login, json=proof(await options_for(fresh), keys[0], 6, **wrong))
            ).status_code == 401
        before = len(mailer.messages)
        cloned = proof(await options_for(fresh), keys[0], 2)
        rejected = await fresh.post(login, json=cloned)
        assert rejected.status_code == 401
        assert len(mailer.messages) == before + 1
        assert mailer.messages[-1].subject == "Mantle rejected a passkey sign-in"
        assert mailer.messages[-1].recipient == OWNER.email

        assert (
            await fresh.post(login, json=proof(await options_for(fresh), keys[1], 0))
        ).status_code == 200
        assert (
            await fresh.post(login, json=proof(await options_for(fresh), keys[1], 0))
        ).status_code == 200
        audit = await PostgresEventLog(database, clock).list(TenantContext(OWNER.id))
        assert [
            event.payload["credential_id"]
            for event in audit
            if event.type == "credential.counter_rejected"
        ] == [ids[0]]

        policy = await admin.registration_policy()
        assert (
            await admin.update_settings(policy.settings_version, {"mfa_required": "none"})
            is not None
        )
        stranger = await other.post(
            "/v1/auth/login", json={"login": OTHER.username, "password": password}
        )
        recent = await other.post(
            "/v1/auth/step-up",
            json={"password": password},
            headers={CSRF_HEADER: stranger.json()["csrf_token"]},
        )
        inaccessible = await other.delete(
            path + "/" + ids[0], headers={CSRF_HEADER: recent.headers[CSRF_HEADER]}
        )
        assert inaccessible.status_code == 404
        for passkey_id in ids:
            removed = await owner.delete(path + "/" + passkey_id, headers=csrf)
            assert removed.status_code == 204
            csrf = {CSRF_HEADER: removed.headers[CSRF_HEADER]}
        assert (await fresh.get("/v1/me")).status_code == 401
        assert (await owner.get("/v1/me")).json()["mfa_enabled"] is False
        assert not await auth.credentials(OWNER.id, "recovery_code")
        assert (
            await fresh.post(login, json=proof(await options_for(fresh), keys[0], 7))
        ).status_code == 401
        for secret in (
            password,
            old_cookie,
            recovery_codes[0],
            str(good["credential"]["response"]["signature"]),
        ):
            assert secret not in caplog.text
            assert all(secret not in str(event.payload) for event in audit)
