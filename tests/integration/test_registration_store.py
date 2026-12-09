"""Registration policy, concurrency, verification and atomic audit writes."""

import asyncio
import json
import os
import socket
from base64 import b32decode
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID

import psycopg
import pytest
import uvicorn
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from mantle.auth.fakes import RecordingMailer
from mantle.auth.mail import MailMessage
from mantle.auth.second_factor import totp_code
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.auth.slider import BROWSER_COOKIE, new_browser_cookie
from mantle.bench.cli import main as bench
from mantle.bench.identity import IDENTITY_OPERATIONS
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.admin_protocol import InstanceAdmin, RegistrationMode
from mantle.substrate.auth import PostgresAuthStore, PostgresRegistrationStore
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryRegistrationStore
from mantle.substrate.auth_protocol import (
    TOTP_INTERVAL,
    AuthStore,
    DuplicateUser,
    RegistrationDraft,
    RegistrationForbidden,
    RegistrationStore,
    UserRecord,
)
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import Event, EventLog


def _reset_registration(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM admin.invite_codes")
        connection.execute("UPDATE admin.instance_settings SET settings = '{}', version = 1")
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a07_'")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_registration(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _reset_registration(migrated_database)
    try:
        yield migrated_database
    finally:
        _reset_registration(migrated_database)


@pytest.fixture
async def registration_database(clean_registration: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_registration.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True, slots=True)
class Stores:
    admin: InstanceAdmin
    users: AuthStore
    events: EventLog
    registrations: RegistrationStore
    clock: FakeClock

    def draft(self, number: int, name: str, *, mail: bool = False) -> RegistrationDraft:
        username = f"a07_{name}"
        return RegistrationDraft(
            UUID(int=700_000 + number),
            username,
            f"{username}@example.test",
            "hash",
            self.clock.now(),
            verification_hash=sha256(username.encode()).digest() if mail else None,
        )

    async def set_mode(self, mode: RegistrationMode) -> None:
        policy = await self.admin.registration_policy()
        await self.admin.update_settings(policy.settings_version, {"registration_mode": mode})


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def registrations(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(datetime.now(UTC))
    if request.param == "postgres":
        database = request.getfixturevalue("registration_database")
        pg_events = PostgresEventLog(database, clock)
        return Stores(
            PostgresInstanceAdmin(database),
            PostgresAuthStore(database),
            pg_events,
            PostgresRegistrationStore(database, pg_events),
            clock,
        )
    admin = InMemoryInstanceAdmin(clock)
    users = InMemoryAuthStore()
    events = InMemoryEventLog(clock)
    return Stores(admin, users, events, InMemoryRegistrationStore(users, admin, events), clock)


async def test_concurrent_bootstrap_creates_one_admin_even_in_closed_mode(
    registrations: Stores,
) -> None:
    await registrations.set_mode("closed")
    founder = registrations.draft(1, "founder", mail=True)
    peer = registrations.draft(2, "peer", mail=True)
    results = await asyncio.gather(
        registrations.registrations.register(founder),
        registrations.registrations.register(peer),
        return_exceptions=True,
    )
    users = [result for result in results if isinstance(result, UserRecord)]
    assert len(users) == 1
    assert sum(isinstance(result, RegistrationForbidden) for result in results) == 1
    admin = users[0]
    assert admin.status == "active" and admin.is_admin and admin.email_verified_at is None
    other = peer if founder.user_id == admin.id else founder
    assert await registrations.users.user_by_id(other.user_id) is None
    events = await registrations.events.list(TenantContext(admin.id))
    assert [(event.type, event.payload) for event in events] == [
        ("user.registered", {"user_id": str(admin.id)}),
    ]
    assert await registrations.events.list(TenantContext(other.user_id)) == []


async def test_conflicting_signup_rolls_back_bootstrap_and_invitation(
    registrations: Stores,
) -> None:
    preexisting = registrations.draft(3, "legacy").account(is_admin=False, mode="invite")
    await registrations.users.create_user(preexisting)
    conflict = registrations.draft(4, "legacy")
    with pytest.raises(DuplicateUser):
        await registrations.registrations.register(conflict)
    assert not (await registrations.admin.registration_policy()).has_admin
    assert await registrations.events.list(TenantContext(conflict.user_id)) == []

    founder = await registrations.registrations.register(registrations.draft(5, "invite_admin"))
    invitation = sha256(b"synthetic registration invitation").digest()
    await registrations.admin.issue_invite(
        UUID(int=700_006),
        invitation,
        founder.id,
        registrations.clock.now() + timedelta(minutes=30),
    )
    with pytest.raises(RegistrationForbidden):
        await registrations.registrations.register(conflict)
    with pytest.raises(DuplicateUser):
        await registrations.registrations.register(replace(conflict, invitation_hash=invitation))
    assert (await registrations.admin.list_invites())[0].used_by is None

    attempts = await asyncio.gather(
        registrations.registrations.register(
            replace(registrations.draft(7, "invited"), invitation_hash=invitation)
        ),
        registrations.registrations.register(
            replace(registrations.draft(8, "repeat_invite"), invitation_hash=invitation)
        ),
        return_exceptions=True,
    )
    accepted = [attempt for attempt in attempts if isinstance(attempt, UserRecord)]
    assert len(accepted) == 1
    invited = accepted[0]
    assert invited.status == "active" and not invited.is_admin
    assert sum(isinstance(attempt, RegistrationForbidden) for attempt in attempts) == 1
    assert (await registrations.admin.list_invites())[0].used_by == invited.id


async def test_open_registration_waits_for_approval_or_verifies_email_once(
    registrations: Stores,
) -> None:
    await registrations.registrations.register(registrations.draft(9, "open_admin"))
    await registrations.set_mode("open")
    approval = await registrations.registrations.register(registrations.draft(10, "waiting"))
    assert approval.status == "pending_approval"
    verifying = registrations.draft(11, "mail_member", mail=True)
    pending = await registrations.registrations.register(verifying)
    assert pending.status == "pending_verification"
    digest = verifying.verification_hash
    assert digest is not None
    assert not await registrations.registrations.verify_registration_email(
        digest, verifying.verification_expires_at
    )
    now = registrations.clock.now()
    await registrations.users.update_user(pending.id, {"status": "suspended"})
    assert not await registrations.registrations.verify_registration_email(digest, now)
    await registrations.users.update_user(pending.id, {"status": "pending_verification"})
    results = await asyncio.gather(
        registrations.registrations.verify_registration_email(digest, now),
        registrations.registrations.verify_registration_email(digest, now),
    )
    assert sorted(results) == [False, True]
    fresh = await registrations.users.user_by_id(pending.id)
    assert fresh is not None and fresh.status == "active" and fresh.email_verified_at == now
    events = await registrations.events.list(TenantContext(pending.id))
    assert [event.type for event in events] == ["user.registered", "user.verified"]
    assert all(event.payload == {"user_id": str(pending.id)} for event in events)


@pytest.mark.integration
async def test_postgres_audit_failure_rolls_back_the_entire_registration(
    registration_database: Database,
) -> None:
    class UnavailableAudit(RuntimeError):
        pass

    class FailedEventLog(PostgresEventLog):
        async def _append_account_event(
            self,
            work: DatabaseUnitOfWork,
            user_id: UUID,
            event_type: Literal["user.registered", "user.verified"],
        ) -> Event:
            await super()._append_account_event(work, user_id, event_type)
            raise UnavailableAudit

    database = registration_database
    clock = FakeClock(datetime.now(UTC))
    users = PostgresAuthStore(database)
    admin = PostgresInstanceAdmin(database)
    good_events = PostgresEventLog(database, clock)
    stores = Stores(
        admin, users, good_events, PostgresRegistrationStore(database, good_events), clock
    )
    failing = PostgresRegistrationStore(database, FailedEventLog(database, clock))
    founder = stores.draft(12, "rollback_admin")

    async with database.unscoped_unit_of_work() as work:
        with pytest.raises(UnavailableAudit):
            await failing.register(founder, work=work)
        assert not (await admin.registration_policy(work=work)).has_admin
    assert await users.user_by_id(founder.user_id) is None
    assert await good_events.list(TenantContext(founder.user_id)) == []
    assert (await stores.registrations.register(founder)).is_admin

    invitation = sha256(b"audit rollback invitation").digest()
    await admin.issue_invite(
        UUID(int=700_013), invitation, founder.user_id, clock.now() + timedelta(minutes=30)
    )
    member = replace(stores.draft(14, "rollback_member", mail=True), invitation_hash=invitation)
    with pytest.raises(UnavailableAudit):
        await failing.register(member)
    assert (await admin.list_invites())[0].used_by is None
    assert await users.user_by_id(member.user_id) is None
    assert await good_events.list(TenantContext(member.user_id)) == []
    assert member.verification_hash is not None
    assert not await stores.registrations.verify_registration_email(
        member.verification_hash, clock.now()
    )
    assert (await stores.registrations.register(member)).status == "pending_verification"
    with pytest.raises(UnavailableAudit):
        await failing.verify_registration_email(member.verification_hash, clock.now())
    pending = await users.user_by_id(member.user_id)
    assert pending is not None and pending.status == "pending_verification"
    assert await stores.registrations.verify_registration_email(
        member.verification_hash, clock.now()
    )


async def _visual_proof(client: AsyncClient, database: Database) -> dict[str, object]:
    issued = await client.post("/v1/auth/slider")
    assert issued.status_code == 201
    challenge_id = UUID(issued.json()["id"])
    async with database.unscoped_transaction() as connection:
        x = await connection.fetchval(
            "SELECT gap_x FROM auth.slider_challenges WHERE id = $1", challenge_id
        )
    assert isinstance(x, int)
    trace = [
        {"x": x + offset, "t_ms": elapsed}
        for offset, elapsed in zip(
            (-50, -46, -38, -28, -19, -12, -4, 0),
            (0, 61, 123, 201, 247, 301, 410, 510),
            strict=True,
        )
    ]
    return {"challenge_id": str(challenge_id), "x": x, "trace": trace}


@pytest.mark.integration
async def test_registration_http_flow_on_a_single_connection(
    clean_registration: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class CommittedMailer(RecordingMailer):
        async def send(self, message: MailMessage) -> None:
            if message.subject == "Verify your Mantle email":
                recipient = await PostgresAuthStore(database).user_by_login(message.recipient)
                assert recipient is not None and recipient.status == "pending_verification"
            await super().send(message)

    password = "sunlit synthetic amber field 60"
    mailer = CommittedMailer()
    monkeypatch.setattr("mantle.gateway.app.configure_mailer", lambda _config: mailer)
    secrets_dir = tmp_path / "secrets"
    init_secrets(secrets_dir)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_registration.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secrets_dir,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            features=frozenset({"m1"}),
            public_url="https://accounts.example.test",
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.60", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="https://api.example.test") as client,
        asyncio.timeout(15),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        config = await client.get("/v1/auth/config")
        assert config.status_code == 200 and config.json() == {
            "registration_mode": "open",
            "mail_enabled": True,
            "mfa_methods": ["totp", "recovery_code", "passkey"],
            "slider_required": True,
            "bootstrap_required": True,
        }
        admin = PostgresInstanceAdmin(database)
        founder = await client.post(
            "/v1/auth/register",
            json={
                "username": "a07_http_admin",
                "email": "founder@example.test",
                "password": password,
                "slider": await _visual_proof(client, database),
            },
        )
        assert founder.status_code == 201 and founder.json()["status"] == "active"
        assert not mailer.messages
        config = await client.get("/v1/auth/config")
        assert config.json()["registration_mode"] == "invite"
        assert config.json()["bootstrap_required"] is False
        policy = await admin.registration_policy()
        await admin.update_settings(policy.settings_version, {"registration_mode": "open"})

        member = {
            "username": "a07_http_member",
            "email": "member@example.test",
            "password": password,
        }
        proof = await _visual_proof(client, database)
        invalid = {**member, "password": "tiny", "slider": proof}
        bad_key = {"Idempotency-Key": "registration-validation-fixture"}
        first_bad = await client.post("/v1/auth/register", json=invalid, headers=bad_key)
        repeated_bad = await client.post("/v1/auth/register", json=invalid, headers=bad_key)
        assert first_bad.status_code == repeated_bad.status_code == 422
        assert first_bad.json()["error"]["details"] == {"field": "password"}
        assert repeated_bad.headers["idempotent-replayed"] == "true"
        retry_consumed = await client.post("/v1/auth/register", json={**member, "slider": proof})
        assert retry_consumed.json()["error"]["code"] == "slider_failed"

        visual = await client.post("/v1/auth/slider")
        assert visual.status_code == 201
        alternative = await client.post(
            f"/v1/auth/slider/{visual.json()['id']}/email-fallback", json={"email": member["email"]}
        )
        assert alternative.status_code == 202 and len(mailer.messages) == 1
        code = mailer.messages[0].text.removesuffix(".").rsplit(" ", 1)[1]
        payload = {
            **member,
            "slider": {
                "challenge_id": alternative.json()["id"],
                "proof": alternative.json()["proof"],
                "code": code,
            },
        }
        key = {"Idempotency-Key": "registration-success-fixture"}
        created = await client.post("/v1/auth/register", json=payload, headers=key)
        assert created.status_code == 201 and created.json()["status"] == "pending_verification"
        replay = await client.post("/v1/auth/register", json=payload, headers=key)
        assert replay.json() == created.json() and replay.headers["idempotent-replayed"] == "true"
        assert len(mailer.messages) == 2
        link = mailer.messages[1].text.rsplit(" ", 1)[1]
        assert link.startswith("https://accounts.example.test/verify-email#token=")
        token = link.rsplit("=", 1)[1]

        async with AsyncClient(transport=transport, base_url="https://api.example.test") as peer:
            peer.cookies.set(BROWSER_COOKIE, new_browser_cookie())
            wrong_browser = await peer.post("/v1/auth/register", json=payload, headers=key)
            assert wrong_browser.status_code == 400
            assert wrong_browser.json()["error"]["code"] == "slider_failed"
        verified = await client.post("/v1/auth/verify-email", json={"token": token})
        consumed = await client.post("/v1/auth/verify-email", json={"token": token})
        missing = await client.post("/v1/auth/verify-email", json={"token": "bad"})
        assert verified.status_code == 204
        assert consumed.status_code == missing.status_code == 404
        assert consumed.json()["error"]["code"] == missing.json()["error"]["code"] == "not_found"

        user_id = UUID(created.json()["user_id"])
        owner_events = await PostgresEventLog(database, FakeClock(datetime.now(UTC))).list(
            TenantContext(user_id)
        )
        assert [event.type for event in owner_events] == ["user.registered", "user.verified"]
        assert str(owner_events[0].request_id) == created.headers["x-request-id"]
        cookie = client.cookies.get(BROWSER_COOKIE)
        assert cookie is not None
        for secret in (password, code, token, alternative.json()["proof"], cookie):
            assert secret not in caplog.text
            assert all(secret not in str(event.payload) for event in owner_events)


@pytest.mark.integration
async def test_identity_journey(
    clean_registration: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = "synthetic copper clouds over three valleys"
    origin = "https://mantle.example.test"
    mailer = RecordingMailer()
    monkeypatch.setattr("mantle.gateway.app.configure_mailer", lambda _config: mailer)
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_registration.app),
            secrets_dir=secrets,
            features=frozenset({"m1"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    clock = FakeClock(SystemClock().now())
    app.state.login_clock = clock
    app.state.mfa_clock = clock
    app.state.slider_clock = clock
    app.state.registration_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.106", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=origin) as admin,
        AsyncClient(transport=transport, base_url=origin) as member,
        AsyncClient(transport=transport, base_url=origin) as returning,
        AsyncClient(transport=transport, base_url=origin) as automation,
        asyncio.timeout(20),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)

        founder = await admin.post(
            "/v1/auth/register",
            json={
                "username": "a07_journey_owner",
                "email": "owner@identity.example.test",
                "password": password,
                "slider": await _visual_proof(admin, db),
            },
        )
        assert founder.status_code == 201 and founder.json()["status"] == "active"
        assert not mailer.messages
        signed_in = await admin.post(
            "/v1/auth/login", json={"login": "a07_journey_owner", "password": password}
        )
        assert signed_in.status_code == 200
        admin_headers = {CSRF_HEADER: signed_in.json()["csrf_token"]}
        approved = await admin.post(
            "/v1/auth/step-up", json={"password": password}, headers=admin_headers
        )
        assert approved.status_code == 204
        admin_headers = {CSRF_HEADER: approved.headers[CSRF_HEADER]}
        policy = await admin.get("/admin/v1/settings")
        assert policy.status_code == 200
        updated = await admin.patch(
            "/admin/v1/settings",
            json={
                "registration_mode": "invite",
                "if_version": policy.json()["settings_version"],
            },
            headers=admin_headers,
        )
        assert updated.status_code == 200 and updated.json()["registration_mode"] == "invite"
        expiration = (clock.now() + timedelta(days=1)).isoformat()
        invite = await admin.post(
            "/admin/v1/invites", json={"expires_at": expiration}, headers=admin_headers
        )
        assert invite.status_code == 201
        invite_code = invite.json()["code"]

        account = await member.post(
            "/v1/auth/register",
            json={
                "username": "a07_journey_member",
                "email": "member@identity.example.test",
                "password": password,
                "invite_code": invite_code,
                "slider": await _visual_proof(member, db),
            },
        )
        assert account.status_code == 201 and account.json()["status"] == "pending_verification"
        (verification,) = [
            message for message in mailer.messages if message.subject == "Verify your Mantle email"
        ]
        assert verification.recipient == "member@identity.example.test"
        verification_url = verification.text.rsplit(" ", 1)[1]
        assert verification_url.startswith(origin + "/verify-email#token=")
        verification_token = verification_url.rsplit("=", 1)[1]
        verified = await member.post("/v1/auth/verify-email", json={"token": verification_token})
        assert verified.status_code == 204
        credentials = {"login": "a07_journey_member", "password": password}
        signed_in = await member.post("/v1/auth/login", json=credentials)
        assert signed_in.status_code == 200 and not signed_in.json()["mfa_required"]
        confirmed = await member.post(
            "/v1/auth/step-up",
            json={"password": password},
            headers={CSRF_HEADER: signed_in.json()["csrf_token"]},
        )
        assert confirmed.status_code == 204
        member_headers = {CSRF_HEADER: confirmed.headers[CSRF_HEADER]}
        enrollment = await member.post("/v1/me/totp", headers=member_headers)
        assert enrollment.status_code == 200
        seed = enrollment.json()["secret"]
        counter = int(clock.now().timestamp()) // TOTP_INTERVAL
        setup_code = totp_code(b32decode(seed), counter)
        enrolled = await member.post(
            "/v1/me/totp/confirm", json={"code": setup_code}, headers=member_headers
        )
        assert enrolled.status_code == 200

        pending = await returning.post("/v1/auth/login", json=credentials)
        assert pending.status_code == 200 and pending.json()["mfa_required"]
        assert (await returning.get("/v1/me")).status_code == 401
        clock.advance(timedelta(seconds=TOTP_INTERVAL))
        login_code = totp_code(b32decode(seed), counter + 1)
        completed = await returning.post(
            "/v1/auth/mfa",
            json={"code": login_code},
            headers={CSRF_HEADER: pending.json()["csrf_token"]},
        )
        assert completed.status_code == 200
        profile = await returning.get("/v1/me")
        assert profile.status_code == 200 and profile.json()["mfa_enabled"]
        user_id = profile.json()["user_id"]
        returning_headers = {CSRF_HEADER: completed.json()["csrf_token"]}
        clock.advance(timedelta(minutes=11))
        draft = {
            "name": "Identity journey",
            "expires_at": expiration,
            "grants": [{"scope_pattern": f"user:{user_id}", "ops": ["account.read"]}],
        }
        stale = await returning.post("/v1/tokens", json=draft, headers=returning_headers)
        assert stale.status_code == 401 and stale.json()["error"]["code"] == "step_up_required"
        proof = totp_code(b32decode(seed), int(clock.now().timestamp()) // TOTP_INTERVAL)
        recent = await returning.post(
            "/v1/auth/step-up", json={"code": proof}, headers=returning_headers
        )
        assert recent.status_code == 204
        returning_headers = {CSRF_HEADER: recent.headers[CSRF_HEADER]}
        issued = await returning.post("/v1/tokens", json=draft, headers=returning_headers)
        assert issued.status_code == 201
        token = issued.json()["token"]
        bearer = {"Authorization": f"Bearer {token}"}
        token_profile = await automation.get("/v1/me", headers=bearer)
        assert token_profile.status_code == 200 and token_profile.json()["user_id"] == user_id
        revoke = await returning.delete(
            f"/v1/tokens/{issued.json()['id']}", headers=returning_headers
        )
        assert revoke.status_code == 204
        assert (await automation.get("/v1/me", headers=bearer)).status_code == 401

        member_session = member.cookies[SESSION_COOKIE]
        returning_session = returning.cookies[SESSION_COOKIE]
        assert (await member.get("/v1/me")).status_code == 200
        ended = await returning.delete("/v1/me/sessions", headers=returning_headers)
        assert ended.status_code == 204
        for session in (member_session, returning_session):
            replay = await automation.get(
                "/v1/me", headers={"Cookie": f"{SESSION_COOKIE}={session}"}
            )
            assert replay.status_code == 401
        assert (await admin.get("/admin/v1/settings")).status_code == 200
        for secret in (
            password,
            invite_code,
            verification_token,
            seed,
            setup_code,
            login_code,
            proof,
            token,
            member_session,
            returning_session,
            *enrolled.json()["recovery_codes"],
        ):
            assert secret not in caplog.text

        audit = await PostgresEventLog(db, clock).list(TenantContext(UUID(user_id)), limit=100)
        assert {"user.registered", "user.verified", "token.created", "token.revoked"} <= {
            event.type for event in audit
        }
        for secret in (password, invite_code, verification_token, seed, token):
            assert all(secret not in str(event.payload) for event in audit)


@pytest.mark.integration
async def test_identity_http_benchmark(
    clean_registration: DatabaseUrls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_registration.app),
            secrets_dir=secrets,
            features=frozenset({"m1"}),
        )
    )
    login = "a07_bench_member"
    email = "benchmark@identity.example.test"
    password = "synthetic sandstone valleys under silver skies"
    monkeypatch.setenv("MANTLE_BENCH_PASSWORD", password)
    measured = os.getenv("MANTLE_TEST_IDENTITY_BENCH_REPORT")
    report_path = Path(measured) if measured else tmp_path / "identity-results.json"
    budgets = Path(__file__).resolve().parents[2] / "bench" / "budgets.json"

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, ws="none", log_config=None)
        )
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(30):
                while not server.started or (db := await app.state.databases.get()) is None:
                    if serving.done():
                        await serving
                        pytest.fail("Local identity benchmark gateway stopped before startup")
                    await asyncio.sleep(0.01)
                auth = PostgresAuthStore(db)
                digest = await app.state.password_hasher.hash_new(
                    password, username=login, email=email
                )
                await auth.create_user(
                    UserRecord(UUID(int=1600), login, email, digest, "active", SystemClock().now())
                )
                status = await asyncio.to_thread(
                    bench,
                    [
                        "run",
                        "--base-url",
                        f"http://127.0.0.1:{port}",
                        "--samples",
                        "20",
                        "--identity-login",
                        login,
                        "--budgets",
                        str(budgets),
                        "--output",
                        str(report_path),
                    ],
                )
                report = json.loads(report_path.read_text(encoding="utf-8"))
                assert status == 0, report["failures"]
                assert set(report["service_p95_ms"]) == set(IDENTITY_OPERATIONS)
                user = await auth.user_by_login(login)
                assert user is not None
                assert not await auth.list_sessions(user.id, SystemClock().now())
        finally:
            server.should_exit = True
            await serving
