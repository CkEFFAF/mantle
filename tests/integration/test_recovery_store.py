"""Recovery persistence contracts against memory and PostgreSQL."""

import asyncio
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

from mantle.auth.fakes import RecordingMailer
from mantle.auth.second_factor import totp_code
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore, PostgresRecoveryStore
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryRecoveryStore
from mantle.substrate.auth_protocol import (
    TOTP_INTERVAL,
    AuthStore,
    CredentialKind,
    CredentialRecord,
    DuplicateUser,
    RecoveryLink,
    RecoveryStore,
    SecondFactorUse,
    SessionRecord,
    UserRecord,
)
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import AccountEventType, Event, EventLog

NOW = datetime(2026, 12, 9, tzinfo=UTC)
OWNER = UserRecord(
    UUID(int=1_000_001),
    "a10_owner",
    "owner@example.test",
    "old fixture hash",
    "active",
    NOW,
)
PEER = UserRecord(
    UUID(int=1_000_002),
    "a10_peer",
    "peer@example.test",
    "peer fixture hash",
    "active",
    NOW,
)


def _clear(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a10_'")
        connection.execute("DELETE FROM auth.rate_buckets WHERE left(key, 9) = 'recovery:'")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_recovery(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _clear(migrated_database)
    try:
        yield migrated_database
    finally:
        _clear(migrated_database)


@pytest.fixture
async def recovery_database(clean_recovery: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_recovery.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    recovery: RecoveryStore
    events: EventLog


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(NOW)
    if request.param == "postgres":
        database = request.getfixturevalue("recovery_database")
        postgres_events = PostgresEventLog(database, clock)
        return Stores(
            PostgresAuthStore(database),
            PostgresRecoveryStore(database, postgres_events),
            postgres_events,
        )
    auth = InMemoryAuthStore()
    events = InMemoryEventLog(clock)
    return Stores(auth, InMemoryRecoveryStore(auth, events), events)


def _link(number: int) -> RecoveryLink:
    return RecoveryLink(
        UUID(int=1_000_100 + number), sha256(f"recovery link {number}".encode()).digest(), NOW
    )


def _session(number: int, user: UserRecord, *, stepped: bool = True) -> SessionRecord:
    created = NOW - timedelta(minutes=20)
    return SessionRecord(
        UUID(int=1_000_300 + number),
        user.id,
        sha256(f"recovery session {number}".encode()).digest(),
        b"c" * 32,
        created,
        NOW,
        NOW + timedelta(days=14),
        NOW + timedelta(days=30),
        step_up_at=NOW if stepped else NOW - timedelta(minutes=11),
    )


async def test_concurrent_reset_consumes_once_and_revokes_sessions(stores: Stores) -> None:
    user = replace(OWNER, failed_logins=10, locked_until=NOW + timedelta(minutes=15))
    await stores.auth.create_user(user)
    await stores.auth.create_user(PEER)
    owned = (_session(1, user), _session(2, user))
    stranger = _session(3, PEER)
    for session in (*owned, stranger):
        await stores.auth.create_session(session)
    link, sibling = _link(1), _link(2)
    for issued in (link, sibling):
        assert await stores.recovery.issue_reset(user, issued)
    assert await stores.recovery.reset_account(link.token_hash, link.expires_at) is None
    results = await asyncio.gather(
        *(
            stores.recovery.reset_password(
                user, link.token_hash, "new fixture hash", NOW, factor=None
            )
            for _ in range(2)
        )
    )
    assert sorted(results) == ["done", "not_found"]
    assert await stores.recovery.reset_account(sibling.token_hash, NOW) is None
    fresh = await stores.auth.user_by_id(user.id)
    assert fresh is not None and fresh.password_hash == "new fixture hash"
    assert fresh.failed_logins == 0 and fresh.locked_until is None
    assert await stores.auth.list_sessions(user.id, NOW) == []
    assert await stores.auth.list_sessions(PEER.id, NOW) == [stranger]
    events = await stores.events.list(TenantContext(user.id))
    assert sorted(event.type for event in events) == [
        "password.reset",
        "session.revoked",
        "session.revoked",
    ]
    assert await stores.events.list(TenantContext(PEER.id)) == []


async def test_password_change_rechecks_step_up_and_preserves_current_session(
    stores: Stores,
) -> None:
    await stores.auth.create_user(OWNER)
    await stores.auth.create_user(PEER)
    current, old, stranger = (
        _session(4, OWNER),
        _session(5, OWNER, stepped=False),
        _session(6, PEER),
    )
    for session in (current, old, stranger):
        await stores.auth.create_session(session)
    reset = _link(3)
    assert await stores.recovery.issue_reset(OWNER, reset)
    assert await stores.recovery.change_password(OWNER, old.id, "new", NOW) == "step_up_required"
    assert (
        await stores.recovery.change_password(OWNER, stranger.id, "new", NOW) == "unauthenticated"
    )
    assert await stores.recovery.change_password(OWNER, current.id, "new", NOW) == "done"
    assert await stores.auth.list_sessions(OWNER.id, NOW) == [current]
    assert await stores.recovery.reset_account(reset.token_hash, NOW) is None
    assert (
        await stores.recovery.change_password(OWNER, current.id, "stale", NOW) == "unauthenticated"
    )


async def test_email_change_replaces_pending_link_validates_uniqueness_and_ages_out(
    stores: Stores,
) -> None:
    await stores.auth.create_user(OWNER)
    await stores.auth.create_user(PEER)
    owner_session, peer_session = _session(7, OWNER), _session(8, PEER)
    for session in (owner_session, peer_session):
        await stores.auth.create_session(session)
    first, next_, competitor, reset = _link(4), _link(5), _link(6), _link(7)
    assert await stores.recovery.issue_reset(PEER, reset)
    with pytest.raises(DuplicateUser):
        await stores.recovery.begin_email_change(OWNER.id, owner_session.id, PEER.email, first)
    target = "shared@example.test"
    assert (
        await stores.recovery.begin_email_change(
            OWNER.id, owner_session.id, "first@example.test", first
        )
        == "done"
    )
    assert (
        await stores.recovery.begin_email_change(OWNER.id, owner_session.id, target, next_)
        == "done"
    )
    assert (
        await stores.recovery.begin_email_change(PEER.id, peer_session.id, target, competitor)
        == "done"
    )
    assert not await stores.recovery.confirm_email_change(first.token_hash, NOW)
    assert not await stores.recovery.confirm_email_change(
        competitor.token_hash, competitor.expires_at
    )
    assert await stores.recovery.reset_account(competitor.token_hash, NOW) is None
    assert await stores.auth.user_by_id(OWNER.id) == OWNER
    assert await stores.recovery.confirm_email_change(competitor.token_hash, NOW)
    assert not await stores.recovery.confirm_email_change(competitor.token_hash, NOW)
    with pytest.raises(DuplicateUser):
        await stores.recovery.confirm_email_change(next_.token_hash, NOW)
    assert await stores.auth.user_by_id(OWNER.id) == OWNER
    verified = await stores.auth.user_by_id(PEER.id)
    assert verified is not None and verified.email == target and verified.email_verified_at == NOW
    assert await stores.recovery.reset_account(reset.token_hash, NOW) is None


@pytest.mark.parametrize("kind", ("totp", "recovery_code"))
async def test_reset_consumes_mfa_proof_without_allowing_replay(
    stores: Stores,
    kind: CredentialKind,
) -> None:
    user = replace(OWNER, mfa_enabled=True)
    await stores.auth.create_user(user)
    record = CredentialRecord(
        UUID(int=1_000_701), user.id, kind, NOW, secret=b"a" * 32, confirmed_at=NOW
    )
    await stores.auth.add_credential(record)
    first, second = _link(8), _link(9)
    factor = SecondFactorUse(
        record, int(NOW.timestamp()) // TOTP_INTERVAL if kind == "totp" else None
    )
    assert await stores.recovery.issue_reset(user, first)
    assert (
        await stores.recovery.reset_password(user, first.token_hash, "new", NOW, factor=None)
        == "mfa_required"
    )
    assert (
        await stores.recovery.reset_password(user, first.token_hash, "new", NOW, factor=factor)
        == "done"
    )
    fresh = await stores.auth.user_by_id(user.id)
    assert fresh is not None and await stores.recovery.issue_reset(fresh, second)
    assert (
        await stores.recovery.reset_password(fresh, second.token_hash, "replay", NOW, factor=factor)
        == "mfa_required"
    )
    assert await stores.recovery.reset_account(second.token_hash, NOW) == fresh


@pytest.mark.integration
async def test_failed_recovery_audit_rolls_back_password_token_factor_and_sessions(
    recovery_database: Database,
) -> None:
    class AuditFailure(RuntimeError):
        pass

    class FailingAudit(PostgresEventLog):
        async def _append_account_event(
            self,
            work: DatabaseUnitOfWork,
            user_id: UUID,
            event_type: AccountEventType,
            metadata: Mapping[str, JsonValue] | None = None,
        ) -> Event:
            event = await super()._append_account_event(work, user_id, event_type, metadata)
            if event_type == "password.reset":
                raise AuditFailure
            return event

    auth = PostgresAuthStore(recovery_database)
    user = replace(OWNER, mfa_enabled=True)
    await auth.create_user(user)
    session = _session(9, user)
    await auth.create_session(session)
    code = CredentialRecord(UUID(int=1_000_702), user.id, "recovery_code", NOW, secret=b"r" * 32)
    await auth.add_credential(code)
    store = PostgresRecoveryStore(
        recovery_database, FailingAudit(recovery_database, FakeClock(NOW))
    )
    link = _link(10)
    assert await store.issue_reset(user, link)
    with pytest.raises(AuditFailure):
        await store.reset_password(user, link.token_hash, "new", NOW, factor=SecondFactorUse(code))
    assert await store.reset_account(link.token_hash, NOW) == user
    assert await auth.list_sessions(user.id, NOW) == [session]
    assert await auth.credentials(user.id, "recovery_code") == [code]
    assert (
        await PostgresEventLog(recovery_database, FakeClock(NOW)).list(TenantContext(user.id)) == []
    )


async def _challenge(client: AsyncClient, database: Database) -> dict[str, object]:
    created = await client.post("/v1/auth/slider")
    assert created.status_code == 201
    challenge = UUID(created.json()["id"])
    async with database.unscoped_transaction() as connection:
        x = await connection.fetchval(
            "SELECT gap_x FROM auth.slider_challenges WHERE id = $1", challenge
        )
    assert isinstance(x, int)
    return {
        "challenge_id": str(challenge),
        "x": x,
        "trace": [
            {"x": x + offset, "t_ms": elapsed}
            for offset, elapsed in zip(
                (-50, -46, -38, -28, -19, -12, -4, 0),
                (0, 61, 123, 201, 247, 301, 410, 510),
                strict=True,
            )
        ],
    }


@pytest.mark.integration
async def test_credential_http_flows_step_up_cookie_and_mail(
    clean_recovery: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailer = RecordingMailer()
    monkeypatch.setattr("mantle.gateway.app.configure_mailer", lambda _config: mailer)
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_recovery.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secrets,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            features=frozenset({"m1"}),
            public_url="https://mantle.example.test",
        )
    )
    clock = FakeClock(NOW)
    app.state.recovery_clock = clock
    app.state.registration_clock = clock
    app.state.slider_clock = clock
    app.state.login_clock = clock
    base = "https://mantle.example.test"
    transport = ASGITransport(app=app, client=("192.0.2.97", 12345))
    original = "synthetic grass ocean winter"
    changed = "synthetic fog planet spring"
    recovered = "synthetic bicycle evening river"

    async def sign_in(client: AsyncClient, login: str, password: str) -> dict[str, str]:
        result = await client.post("/v1/auth/login", json={"login": login, "password": password})
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    def tokens(subject: str) -> list[str]:
        selected = [message for message in mailer.messages if message.subject == subject]
        return [message.text.rsplit("#token=", 1)[1] for message in selected]

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=base) as owner,
        AsyncClient(transport=transport, base_url=base) as second_device,
        AsyncClient(transport=transport, base_url=base) as anonymous,
        asyncio.timeout(25),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(database)
        for user in (OWNER, PEER):
            hashed = await app.state.password_hasher.hash_new(
                original, username=user.username, email=user.email
            )
            await auth.create_user(replace(user, password_hash=hashed))
        body = {"current": original, "new": changed}
        assert (await anonymous.post("/v1/me/password", json=body)).status_code == 401
        csrf = await sign_in(owner, OWNER.username, original)
        await sign_in(second_device, OWNER.username, original)
        assert (await owner.post("/v1/me/password", json=body)).status_code == 403
        old = await owner.post("/v1/me/password", json=body, headers=csrf)
        assert old.status_code == 401 and old.json()["error"]["code"] == "step_up_required"
        cookie = owner.cookies.get(SESSION_COOKIE)
        assert cookie is not None
        stepped = await owner.post("/v1/auth/step-up", json={"password": original}, headers=csrf)
        assert stepped.status_code == 204
        csrf = {CSRF_HEADER: stepped.headers[CSRF_HEADER]}
        assert owner.cookies.get(SESSION_COOKIE) != cookie
        wrong_current = await owner.post(
            "/v1/me/password", json={**body, "current": "incorrect synthetic phrase"}, headers=csrf
        )
        assert (
            wrong_current.status_code == 401
            and wrong_current.json()["error"]["code"] == "unauthenticated"
        )
        assert (await owner.post("/v1/me/password", json=body, headers=csrf)).status_code == 204
        assert (await second_device.get("/v1/me")).status_code == 401
        assert (await owner.get("/v1/me")).status_code == 200

        duplicate = await owner.post("/v1/me/email", json={"email": PEER.email}, headers=csrf)
        assert duplicate.status_code == 409
        for address in ("previous@example.test", "verified@example.test"):
            result = await owner.post("/v1/me/email", json={"email": address}, headers=csrf)
            assert result.status_code == 202
        expired, valid = tokens("Confirm your new Mantle email")
        assert (await owner.get("/v1/me")).json()["email"] == OWNER.email
        assert (
            await anonymous.post("/v1/auth/verify-email", json={"token": expired})
        ).status_code == 404
        assert (
            await anonymous.post("/v1/auth/verify-email", json={"token": valid})
        ).status_code == 204
        assert (
            await anonymous.post("/v1/auth/verify-email", json={"token": valid})
        ).status_code == 404
        assert (await owner.get("/v1/me")).json()["email"] == "verified@example.test"

        rejected = await anonymous.post(
            "/v1/auth/password-reset", json={"email": "verified@example.test"}
        )
        assert rejected.status_code == 400 and rejected.json()["error"]["code"] == "slider_required"
        requests = []
        for address in ("verified@example.test", "unknown@example.test"):
            requests.append(
                await anonymous.post(
                    "/v1/auth/password-reset",
                    json={"email": address, "slider": await _challenge(anonymous, database)},
                )
            )
        assert requests[0].status_code == requests[1].status_code == 202
        assert requests[0].content == requests[1].content == b""
        [reset_token] = tokens("Reset your Mantle password")
        payload = {"token": reset_token, "password": recovered}
        assert (
            await anonymous.post("/v1/auth/password-reset/confirm", json=payload)
        ).status_code == 204
        assert (
            await anonymous.post("/v1/auth/password-reset/confirm", json=payload)
        ).status_code == 404
        assert (await owner.get("/v1/me")).status_code == 401
        assert await sign_in(anonymous, "verified@example.test", recovered)

        await auth.update_user(PEER.id, {"mfa_enabled": True})
        seed = b"12345678901234567890"
        credential = UUID(int=1_000_703)
        sealed = app.state.credential_cipher.encrypt(credential, seed)
        await auth.add_credential(
            CredentialRecord(
                credential,
                PEER.id,
                "totp",
                NOW,
                secret=sealed.ciphertext,
                key_version=sealed.key_id,
                confirmed_at=NOW,
            )
        )
        requested = await anonymous.post(
            "/v1/auth/password-reset",
            json={"email": PEER.email, "slider": await _challenge(anonymous, database)},
        )
        assert requested.status_code == 202
        mfa_token = tokens("Reset your Mantle password")[-1]
        mfa_payload = {"token": mfa_token, "password": recovered}
        missing = await anonymous.post("/v1/auth/password-reset/confirm", json=mfa_payload)
        assert missing.status_code == 401 and missing.json()["error"]["code"] == "mfa_required"
        proof = totp_code(seed, int(NOW.timestamp()) // TOTP_INTERVAL)
        accepted = await anonymous.post(
            "/v1/auth/password-reset/confirm", json={**mfa_payload, "code": proof}
        )
        assert accepted.status_code == 204
        assert (await anonymous.get("/v1/me")).status_code == 200
        events = await PostgresEventLog(database, clock).list(TenantContext(OWNER.id))
        assert {"password.changed", "password.reset", "email.changed"} <= {
            event.type for event in events
        }
        for raw in (
            reset_token,
            mfa_token,
            original,
            changed,
            recovered,
            expired,
            valid,
            proof,
            cookie,
        ):
            assert raw not in caplog.text
            assert all(raw not in str(event.payload) for event in events)
