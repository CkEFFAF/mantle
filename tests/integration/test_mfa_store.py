"""TOTP and browser-session contracts against both stores."""

import asyncio
from base64 import b32decode
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import JsonValue, SecretStr

from mantle.auth.second_factor import totp_code
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE, session_digest
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.admin_protocol import InstanceAdmin
from mantle.substrate.auth import PostgresAuthStore, PostgresMfaStore
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryMfaStore
from mantle.substrate.auth_protocol import (
    TOTP_INTERVAL,
    AuthStore,
    CredentialRecord,
    MfaStore,
    SecondFactorUse,
    SessionRecord,
    UserRecord,
)
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import AccountEventType, Event, EventLog

NOW = datetime(2026, 12, 9, tzinfo=UTC)
USER = UserRecord(
    UUID(int=1_101_001), "a11_reader", "a11@example.test", "fixture", "active", NOW, is_admin=True
)


def _clean(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a11_'")
        connection.execute("DELETE FROM auth.rate_buckets WHERE left(key, 4) = 'mfa:'")
        connection.execute("DELETE FROM admin.invite_codes")
        connection.execute("UPDATE admin.instance_settings SET settings = '{}', version = 1")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_mfa(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _clean(migrated_database)
    try:
        yield migrated_database
    finally:
        _clean(migrated_database)


@pytest.fixture
async def mfa_database(clean_mfa: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_mfa.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    mfa: MfaStore
    events: EventLog
    admin: InstanceAdmin


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(NOW)
    if request.param == "postgres":
        db = request.getfixturevalue("mfa_database")
        events = PostgresEventLog(db, clock)
        return Stores(
            PostgresAuthStore(db), PostgresMfaStore(db, events), events, PostgresInstanceAdmin(db)
        )
    auth, fake_events, admin = (
        InMemoryAuthStore(),
        InMemoryEventLog(clock),
        InMemoryInstanceAdmin(clock),
    )
    return Stores(auth, InMemoryMfaStore(auth, admin, fake_events), fake_events, admin)


def _session(n: int, *, pending: bool = False) -> SessionRecord:
    return SessionRecord(
        UUID(int=1_103_000 + n),
        USER.id,
        sha256(f"test session {n}".encode()).digest(),
        b"c" * 32,
        NOW,
        NOW,
        NOW + timedelta(minutes=5 if pending else 120),
        NOW + timedelta(minutes=5 if pending else 240),
        step_up_at=None if pending else NOW,
        mfa_pending=pending,
    )


def _setup(n: int, session: SessionRecord) -> CredentialRecord:
    return CredentialRecord(
        UUID(int=1_102_000 + n),
        USER.id,
        "totp",
        NOW,
        secret=b"b" * 48,
        key_version="fixture",
        public_data={"setup_session_id": str(session.id)},
    )


def _code(n: int) -> CredentialRecord:
    return CredentialRecord(
        UUID(int=1_104_000 + n),
        USER.id,
        "recovery_code",
        NOW,
        secret=b"c" * 32,
        key_version="fixture",
    )


async def test_setup_replacement_binds_to_session_then_rotates_and_enforces_policy(
    stores: Stores,
) -> None:
    await stores.auth.create_user(USER)
    first, second, confirmed, disabled = (_session(n) for n in range(1, 5))
    for session in (first, second):
        await stores.auth.create_session(session)
    old, new = _setup(1, first), _setup(2, second)
    assert await stores.mfa.begin_totp(first.id, old, NOW) == "done"
    assert await stores.mfa.pending_totp(USER.id, first.id, NOW) == old
    assert await stores.mfa.begin_totp(second.id, new, NOW) == "done"
    assert await stores.mfa.pending_totp(USER.id, first.id, NOW) is None
    assert await stores.mfa.pending_totp(USER.id, second.id, NOW + timedelta(minutes=10)) is None
    step = int(NOW.timestamp()) // TOTP_INTERVAL
    assert await stores.mfa.confirm_totp(first.id, confirmed, old, step, (_code(1),)) == "not_found"
    assert await stores.mfa.confirm_totp(first.id, confirmed, new, step, (_code(1),)) == "not_found"
    assert await stores.mfa.confirm_totp(second.id, confirmed, new, step, (_code(1),)) == "done"
    [credential] = await stores.auth.credentials(USER.id, "totp")
    assert credential.confirmed_at == NOW and credential.public_data == {"last_step": step}
    assert await stores.auth.list_sessions(USER.id, NOW) == [confirmed]
    assert await stores.mfa.begin_totp(confirmed.id, _setup(3, confirmed), NOW) == "already_exists"
    assert (
        await stores.mfa.regenerate_recovery_codes(USER.id, confirmed.id, (_code(2),), NOW)
        == "done"
    )
    assert await stores.auth.credentials(USER.id, "recovery_code") == [_code(2)]

    policy = await stores.admin.registration_policy()
    version = await stores.admin.update_settings(
        policy.settings_version, {"mfa_required": "admins"}
    )
    assert version is not None
    assert await stores.mfa.disable_totp(confirmed.id, disabled) == "required"
    assert await stores.auth.list_sessions(USER.id, NOW) == [confirmed]
    assert await stores.admin.update_settings(version, {"mfa_required": "none"}) is not None
    assert await stores.mfa.disable_totp(confirmed.id, disabled) == "done"
    assert await stores.auth.credentials(USER.id, "recovery_code") == []
    assert await stores.auth.credentials(USER.id, "totp") == []
    active = await stores.auth.user_by_id(USER.id)
    assert active is not None and not active.mfa_enabled
    assert await stores.auth.list_sessions(USER.id, NOW) == [disabled]


async def test_single_use_factor_cannot_complete_two_pending_sessions(stores: Stores) -> None:
    await stores.auth.create_user(replace(USER, mfa_enabled=True))
    pending = [_session(n, pending=True) for n in (5, 6)]
    ready = [_session(n) for n in (7, 8)]
    for session in pending:
        await stores.auth.create_session(session)
    code = _code(3)
    await stores.auth.add_credential(code)
    proof = SecondFactorUse(code)
    results = await asyncio.gather(
        *(
            stores.mfa.complete_mfa(old.id, new, proof)
            for old, new in zip(pending, ready, strict=True)
        )
    )
    assert sorted(results) == ["done", "unauthenticated"]
    assert (
        sum(not session.mfa_pending for session in await stores.auth.list_sessions(USER.id, NOW))
        == 1
    )
    assert (await stores.auth.credentials(USER.id, "recovery_code"))[0].used_at == NOW
    events = await stores.events.list(TenantContext(USER.id))
    assert [event.type for event in events] == ["session.revoked", "session.created"]


@pytest.mark.integration
async def test_failed_audit_rolls_back_login_rotation_and_factor_consumption(
    mfa_database: Database,
) -> None:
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

    auth = PostgresAuthStore(mfa_database)
    await auth.create_user(replace(USER, mfa_enabled=True))
    pending, ready = _session(9, pending=True), _session(10)
    await auth.create_session(pending)
    code = _code(4)
    await auth.add_credential(code)
    store = PostgresMfaStore(mfa_database, FailingLog(mfa_database, FakeClock(NOW)))
    with pytest.raises(AuditFailure):
        await store.complete_mfa(pending.id, ready, SecondFactorUse(code))
    assert await auth.list_sessions(USER.id, NOW) == [pending]
    assert await auth.credentials(USER.id, "recovery_code") == [code]


@pytest.mark.integration
async def test_browser_can_enroll_sign_in_with_mfa_and_regenerate_codes(
    clean_mfa: DatabaseUrls,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_mfa.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secrets,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            features=frozenset({"m1"}),
        )
    )
    clock = FakeClock(NOW)
    app.state.mfa_clock = clock
    app.state.login_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.92", 12345))
    base = "https://mantle.example.test"
    password = "synthetic grey orchard passage"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=base) as owner,
        AsyncClient(transport=transport, base_url=base) as next_login,
        asyncio.timeout(20),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(database)
        hashed = await app.state.password_hasher.hash_new(
            password, username=USER.username, email=USER.email
        )
        await auth.create_user(replace(USER, password_hash=hashed))
        signed_in = await owner.post(
            "/v1/auth/login", json={"login": USER.username, "password": password}
        )
        assert signed_in.status_code == 200
        headers = {CSRF_HEADER: signed_in.json()["csrf_token"]}
        old_cookie = owner.cookies.get(SESSION_COOKIE)
        token = session_digest(old_cookie)
        assert token is not None and old_cookie is not None
        active = await auth.session_by_token_hash(token)
        assert active is not None
        denied = await owner.post("/v1/me/totp", headers=headers)
        assert denied.status_code == 401 and denied.json()["error"]["code"] == "step_up_required"
        await auth.update_session(active.id, {"step_up_at": NOW})
        started = await owner.post("/v1/me/totp", headers=headers)
        assert started.status_code == 200 and started.headers["Cache-Control"] == "no-store"
        raw_seed = started.json()["secret"]
        code = totp_code(b32decode(raw_seed), int(NOW.timestamp()) // TOTP_INTERVAL)
        confirm = await owner.post("/v1/me/totp/confirm", json={"code": code}, headers=headers)
        assert confirm.status_code == 200
        first_codes = confirm.json()["recovery_codes"]
        assert len(first_codes) == 10 and owner.cookies.get(SESSION_COOKIE) != old_cookie
        login = await next_login.post(
            "/v1/auth/login", json={"login": USER.username, "password": password}
        )
        assert login.json()["mfa_required"] is True
        assert (await next_login.get("/v1/me")).status_code == 401
        assert (await next_login.post("/v1/auth/mfa", json={"code": code})).status_code == 403
        pending_headers = {CSRF_HEADER: login.json()["csrf_token"]}
        replay = await next_login.post("/v1/auth/mfa", json={"code": code}, headers=pending_headers)
        assert replay.status_code == 401
        complete = await next_login.post(
            "/v1/auth/mfa", json={"recovery_code": first_codes[0]}, headers=pending_headers
        )
        assert complete.status_code == 200
        assert (await next_login.get("/v1/me")).status_code == 200
        recent = {CSRF_HEADER: complete.json()["csrf_token"]}
        regen = await next_login.post("/v1/me/recovery-codes", headers=recent)
        assert regen.status_code == 200 and len(regen.json()["recovery_codes"]) == 10
        listed = await auth.credentials(USER.id, "recovery_code")
        assert all(credential.used_at is None for credential in listed)
        disabled = await next_login.delete("/v1/me/totp", headers=recent)
        assert disabled.status_code == 204 and disabled.headers[CSRF_HEADER] != recent[CSRF_HEADER]
        assert (await owner.get("/v1/me")).status_code == 401
        assert (await next_login.get("/v1/me")).json()["mfa_enabled"] is False
        events = await PostgresEventLog(database, clock).list(TenantContext(USER.id))
        for secret in (password, raw_seed, old_cookie, first_codes[0], code):
            assert secret not in caplog.text
            assert all(secret not in str(event.payload) for event in events)
