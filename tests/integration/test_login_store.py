"""Shared login persistence and the real cookie authentication path."""

import asyncio
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from prometheus_client import generate_latest
from pydantic import JsonValue, SecretStr

from mantle.auth.fakes import RecordingMailer
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE, session_digest
from mantle.auth.slider import BROWSER_COOKIE, browser_binding
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.authentication import CurrentPrincipal
from mantle.gateway.telemetry import Metrics
from mantle.substrate.auth import PostgresAuthStore, PostgresLoginStore
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryLoginStore
from mantle.substrate.auth_protocol import (
    AuthStore,
    LoginStore,
    LoginThrottle,
    LoginWindow,
    SessionRecord,
    UserRecord,
)
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import AccountEventType, Event, EventLog

_IP = ip_address("192.0.2.24")
_NOW = datetime(2026, 12, 9, tzinfo=UTC)
_WINDOW = LoginWindow(_NOW, "login:a08:ip", "login:a08:identifier")
_ACCOUNT = UserRecord(
    UUID(int=800_001),
    "a08_member",
    "contract@example.test",
    "fixture hash",
    "active",
    _NOW,
)


def _clean(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a08_'")
        connection.execute("DELETE FROM auth.rate_buckets WHERE left(key, 6) = 'login:'")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_login(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _clean(migrated_database)
    try:
        yield migrated_database
    finally:
        _clean(migrated_database)


@pytest.fixture
async def login_database(clean_login: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_login.app, min_size=1, max_size=5)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    login: LoginStore
    events: EventLog


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(_NOW)
    if request.param == "postgres":
        database = request.getfixturevalue("login_database")
        postgres_auth = PostgresAuthStore(database)
        postgres_events = PostgresEventLog(database, clock)
        return Stores(postgres_auth, PostgresLoginStore(database, postgres_events), postgres_events)
    auth = InMemoryAuthStore()
    events = InMemoryEventLog(clock)
    return Stores(auth, InMemoryLoginStore(auth, events), events)


def _session(number: int, *, now: datetime = _NOW) -> SessionRecord:
    return SessionRecord(
        UUID(int=800_100 + number),
        _ACCOUNT.id,
        sha256(f"synthetic session {number}".encode()).digest(),
        sha256(f"synthetic csrf {number}".encode()).digest(),
        now,
        now,
        now + timedelta(days=14),
        now + timedelta(days=30),
        user_agent="Mantle test client",
        client_ip=_IP,
        browser_binding_hash=b"b" * 32,
    )


async def test_concurrent_failures_count_and_lock_only_once(stores: Stores) -> None:
    await stores.auth.create_user(_ACCOUNT)
    results = await asyncio.gather(
        *(
            stores.login.fail_login(
                _WINDOW, _ACCOUNT, _NOW, ip=_IP, user_agent="Mantle test client"
            )
            for _ in range(12)
        )
    )
    assert sorted(result.ip_failures for result in results) == [*range(1, 11), 10, 10]
    assert sum(result.newly_locked for result in results) == 1
    assert sum(result.locked_until is not None for result in results) == 2
    later = _NOW + timedelta(minutes=2)
    more = await stores.login.fail_login(_WINDOW, _ACCOUNT, later, ip=_IP, user_agent=None)
    assert not more.newly_locked
    assert more.locked_until == _NOW + timedelta(minutes=15)
    user = await stores.auth.user_by_id(_ACCOUNT.id)
    assert user is not None and user.failed_logins == 10
    assert user.locked_until == _NOW + timedelta(minutes=15)
    assert await stores.login.login_failures(_WINDOW, later) == LoginThrottle(10, 10)
    blocked = await stores.login.finish_login(
        _WINDOW,
        _ACCOUNT,
        _session(1, now=later),
        challenge_passed=True,
        replacement_hash=None,
        previous_token_hash=None,
    )
    assert blocked.status == "locked"
    events = await stores.events.list(TenantContext(_ACCOUNT.id))
    assert [event.type for event in events].count("account.locked") == 1
    assert len(events) == 11
    assert all(event.payload["client_ip_prefix"] == "192.0.2.0/24" for event in events)


async def test_missing_identifier_lock_persists_across_failure_windows(stores: Stores) -> None:
    lock_start = _NOW + timedelta(minutes=14)
    results = await asyncio.gather(
        *(
            stores.login.fail_login(_WINDOW, None, lock_start, ip=_IP, user_agent=None)
            for _ in range(12)
        )
    )
    assert sorted(result.ip_failures for result in results) == [*range(1, 11), 10, 10]
    assert not any(result.newly_locked for result in results)

    next_window = replace(_WINDOW, started_at=_NOW + timedelta(minutes=15))
    until = lock_start + timedelta(minutes=15)
    assert await stores.login.login_failures(next_window, next_window.started_at) == LoginThrottle(
        0, 0, until
    )
    rejected = await stores.login.fail_login(
        next_window, None, until - timedelta(seconds=1), ip=_IP, user_agent=None
    )
    assert rejected.locked_until == until
    assert rejected.ip_failures == 0

    recorded = await stores.login.fail_login(next_window, None, until, ip=_IP, user_agent=None)
    assert recorded.locked_until is None
    assert await stores.login.login_failures(next_window, until) == LoginThrottle(1, 1)


async def test_login_rotates_sessions_rehashes_and_retains_browser_history(stores: Stores) -> None:
    await stores.auth.create_user(_ACCOUNT)
    first = _session(1)
    success = await stores.login.finish_login(
        _WINDOW,
        _ACCOUNT,
        first,
        challenge_passed=False,
        replacement_hash="new fixture hash",
        previous_token_hash=None,
    )
    assert success.status == "created" and success.new_browser
    current = await stores.auth.user_by_id(_ACCOUNT.id)
    assert current is not None and current.password_hash == "new fixture hash"
    assert await stores.login.active_session(first.token_hash, _NOW)

    fresh = _session(2, now=_NOW + timedelta(days=15))
    assert await stores.login.active_session(first.token_hash, fresh.created_at) is None
    rotated = await stores.login.finish_login(
        _WINDOW,
        current,
        fresh,
        challenge_passed=False,
        replacement_hash=None,
        previous_token_hash=first.token_hash,
    )
    assert rotated.status == "created" and not rotated.new_browser
    previous = await stores.auth.session_by_token_hash(first.token_hash)
    assert previous is not None and previous.revoked_at == fresh.created_at
    await stores.login.touch_session(fresh.id, fresh.created_at + timedelta(minutes=2))
    loaded = await stores.login.active_session(
        fresh.token_hash, fresh.created_at + timedelta(minutes=2)
    )
    assert loaded is not None and loaded.session.csrf_hash == fresh.csrf_hash
    assert loaded.session.last_seen_at == fresh.created_at + timedelta(minutes=2)
    await stores.auth.update_user(_ACCOUNT.id, {"status": "suspended"})
    assert await stores.login.active_session(fresh.token_hash, fresh.created_at) is None
    events = await stores.events.list(TenantContext(_ACCOUNT.id))
    assert [event.type for event in events] == [
        "login.succeeded",
        "session.created",
        "session.revoked",
        "login.succeeded",
        "session.created",
    ]
    assert events[0].payload["new_browser"] is True and events[3].payload["new_browser"] is False
    assert await stores.events.list(TenantContext(UUID(int=800_002))) == []


@pytest.mark.integration
async def test_audit_failure_rolls_back_login_rotation_and_rehash(login_database: Database) -> None:
    class UnavailableAudit(RuntimeError):
        pass

    class FailedEventLog(PostgresEventLog):
        async def _append_account_event(
            self,
            work: DatabaseUnitOfWork,
            user_id: UUID,
            event_type: AccountEventType,
            metadata: Mapping[str, JsonValue] | None = None,
        ) -> Event:
            record = await super()._append_account_event(work, user_id, event_type, metadata)
            if event_type == "session.created":
                raise UnavailableAudit
            return record

    clock = FakeClock(_NOW)
    users = PostgresAuthStore(login_database)
    await users.create_user(_ACCOUNT)
    previous = _session(1)
    await users.create_session(previous)
    store = PostgresLoginStore(login_database, FailedEventLog(login_database, clock))
    target = _session(2)
    with pytest.raises(UnavailableAudit):
        await store.finish_login(
            _WINDOW,
            _ACCOUNT,
            target,
            challenge_passed=False,
            replacement_hash="new fixture hash",
            previous_token_hash=previous.token_hash,
        )
    assert await store.active_session(previous.token_hash, _NOW)
    assert await users.session_by_token_hash(target.token_hash) is None
    user = await users.user_by_id(_ACCOUNT.id)
    assert user is not None and user.password_hash == _ACCOUNT.password_hash
    assert await PostgresEventLog(login_database, clock).list(TenantContext(_ACCOUNT.id)) == []


@pytest.mark.integration
async def test_cookie_login_csrf_and_rotation_use_real_postgres(
    clean_login: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailer = RecordingMailer()
    monkeypatch.setattr("mantle.gateway.app.configure_mailer", lambda _config: mailer)
    secrets_dir = tmp_path / "secrets"
    init_secrets(secrets_dir)
    metrics = Metrics()
    app = create_app(
        Settings(
            database_url=SecretStr(clean_login.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secrets_dir,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            features=frozenset({"m1"}),
            public_url="https://mantle.example.test",
        ),
        metrics=metrics,
    )
    clock = FakeClock(_NOW)
    app.state.login_clock = clock

    @app.post("/fixture/protected")
    async def protected(principal: CurrentPrincipal) -> dict[str, str]:
        return {"user_id": str(principal.tenant().user_id)}

    transport = ASGITransport(app=app, client=("192.0.2.24", 12345))
    password = "morning synthetic birch meadow"
    payload = {"login": _ACCOUNT.username, "password": password}
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="https://mantle.example.test") as client,
        asyncio.timeout(18),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        users = PostgresAuthStore(database)
        password_hash = await app.state.password_hasher.hash_new(
            password, username=_ACCOUNT.username, email=_ACCOUNT.email
        )
        await users.create_user(replace(_ACCOUNT, password_hash=password_hash))
        before = await client.get("/v1/auth/session")
        assert before.status_code == 401
        initial = await client.post("/v1/auth/login", json=payload)
        assert initial.status_code == 200 and initial.json()["mfa_required"] is False
        cookie_header = next(
            value
            for value in initial.headers.get_list("set-cookie")
            if value.startswith(SESSION_COOKIE)
        )
        assert (
            "HttpOnly" in cookie_header and "Secure" in cookie_header and "Path=/" in cookie_header
        )
        assert "SameSite=lax" in cookie_header and "Domain=" not in cookie_header
        assert initial.headers["Cache-Control"] == "no-store"
        assert len(mailer.messages) == 1
        cookie_one = client.cookies.get(SESSION_COOKIE)
        assert cookie_one is not None
        csrf_one = initial.json()["csrf_token"]
        assert (await client.post("/fixture/protected")).status_code == 403
        assert (
            await client.post("/fixture/protected", headers={CSRF_HEADER: csrf_one})
        ).status_code == 200
        assert (
            await client.post(
                "/fixture/protected", headers=[(CSRF_HEADER, csrf_one), (CSRF_HEADER, csrf_one)]
            )
        ).status_code == 403
        clock.advance(timedelta(minutes=2))
        hashed_cookie = session_digest(cookie_one)
        assert hashed_cookie is not None
        async with AsyncClient(
            transport=transport, base_url="https://mantle.example.test"
        ) as second_tab:
            second_tab.cookies.set(SESSION_COOKIE, cookie_one)
            refreshed, other = await asyncio.gather(
                client.get("/v1/auth/session"), second_tab.get("/v1/auth/session")
            )
            assert refreshed.status_code == other.status_code == 200
            assert refreshed.json()["user_id"] == str(_ACCOUNT.id)
            assert refreshed.json()["csrf_token"] == other.json()["csrf_token"] == csrf_one
            unchanged = await users.session_by_token_hash(hashed_cookie)
            assert unchanged is not None and unchanged.last_seen_at == _NOW
            for tab in (client, second_tab, client):
                assert (
                    await tab.post("/fixture/protected", headers={CSRF_HEADER: csrf_one})
                ).status_code == 200
        assert (
            await client.post(
                "/fixture/protected",
                headers={CSRF_HEADER: csrf_one, "Authorization": "Bearer unsupported"},
            )
        ).status_code == 401
        persisted = await users.session_by_token_hash(hashed_cookie)
        binding_cookie = client.cookies.get(BROWSER_COOKIE)
        assert persisted is not None and persisted.browser_binding_hash == browser_binding(
            binding_cookie
        )
        assert persisted.last_seen_at == clock.now()

        rotated = await client.post("/v1/auth/login", json=payload)
        assert rotated.status_code == 200 and len(mailer.messages) == 1
        csrf_two = rotated.json()["csrf_token"]
        assert csrf_two != csrf_one
        cookie_two = client.cookies.get(SESSION_COOKIE)
        assert cookie_two is not None and cookie_two != cookie_one
        async with AsyncClient(
            transport=transport, base_url="https://mantle.example.test"
        ) as stale:
            stale.cookies.set(SESSION_COOKIE, cookie_one)
            assert (await stale.get("/v1/auth/session")).status_code == 401
        refreshed = await client.get("/v1/auth/session")
        assert refreshed.status_code == 200 and refreshed.json()["csrf_token"] == csrf_two
        assert (
            await client.post("/fixture/protected", headers={CSRF_HEADER: csrf_one})
        ).status_code == 403
        rejected = await client.post("/v1/auth/login", json={**payload, "password": "incorrect"})
        assert rejected.status_code == 401
        counters = generate_latest(metrics.registry)
        assert b'mantle_auth_logins_total{result="success"} 2.0' in counters
        assert b'mantle_auth_logins_total{result="failure"} 1.0' in counters
        assert b"mantle_auth_hash_queue 0.0" in counters
        events = await PostgresEventLog(database, clock).list(TenantContext(_ACCOUNT.id))
        for secret in (password, cookie_one, cookie_two, csrf_one, csrf_two, binding_cookie):
            assert secret is not None
            assert secret not in caplog.text
            assert all(secret not in str(event.payload) for event in events)
