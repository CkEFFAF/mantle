"""Account preferences, atomic session revocation and their HTTP routes."""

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
from pydantic import JsonValue, SecretStr

from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAccountStore, PostgresAuthStore
from mantle.substrate.auth_fakes import InMemoryAccountStore, InMemoryAuthStore
from mantle.substrate.auth_protocol import (
    AccountStore,
    AuthStore,
    SessionRecord,
    UnknownTimeZone,
    UserRecord,
)
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import AccountEventType, Event, EventLog

_NOW = datetime(2026, 12, 9, tzinfo=UTC)
_OWNER = UserRecord(
    UUID(int=900_001),
    "a09_owner",
    "owner@example.test",
    "fixture",
    "active",
    _NOW,
    is_admin=True,
)
_PEER = UserRecord(
    UUID(int=900_002),
    "a09_peer",
    "peer@example.test",
    "fixture",
    "active",
    _NOW,
)


def _reset(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a09_'")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_accounts(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _reset(migrated_database)
    try:
        yield migrated_database
    finally:
        _reset(migrated_database)


@pytest.fixture
async def account_database(clean_accounts: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_accounts.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    accounts: AccountStore
    events: EventLog


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(_NOW)
    if request.param == "postgres":
        database = request.getfixturevalue("account_database")
        events = PostgresEventLog(database, clock)
        return Stores(PostgresAuthStore(database), PostgresAccountStore(database, events), events)
    fake_auth = InMemoryAuthStore()
    fake_events = InMemoryEventLog(clock)
    return Stores(
        fake_auth,
        InMemoryAccountStore(fake_auth, fake_events, time_zones=("UTC", "Asia/Shanghai")),
        fake_events,
    )


def _session(number: int, user: UserRecord, *, expired: bool = False) -> SessionRecord:
    now = _NOW + timedelta(seconds=number)
    idle = _NOW if expired else _NOW + timedelta(days=14)
    return SessionRecord(
        UUID(int=900_100 + number),
        user.id,
        sha256(f"account session {number}".encode()).digest(),
        b"c" * 32,
        now,
        now,
        idle,
        _NOW + timedelta(days=30),
        client_ip=ip_address("192.0.2.48"),
    )


async def test_profile_fields_patch_independently_and_support_explicit_clear(
    stores: Stores,
) -> None:
    await stores.auth.create_user(_OWNER)
    await stores.auth.create_user(_PEER)
    original = await stores.accounts.profile(_OWNER.id)
    assert original is not None and original.locale is None and original.time_zone is None
    await asyncio.gather(
        stores.accounts.update_profile(_OWNER.id, {"locale": "zh-CN"}, _NOW),
        stores.accounts.update_profile(_OWNER.id, {"time_zone": "Asia/Shanghai"}, _NOW),
    )
    profile = await stores.accounts.profile(_OWNER.id)
    assert (
        profile is not None and profile.locale == "zh-CN" and profile.time_zone == "Asia/Shanghai"
    )
    with pytest.raises(UnknownTimeZone):
        await stores.accounts.update_profile(
            _OWNER.id, {"locale": "en", "time_zone": "Invalid/Zone"}, _NOW
        )
    assert await stores.accounts.profile(_OWNER.id) == profile
    cleared = await stores.accounts.update_profile(_OWNER.id, {"locale": None}, _NOW)
    assert cleared is not None and cleared.locale is None and cleared.time_zone == profile.time_zone
    peer = await stores.accounts.profile(_PEER.id)
    assert peer is not None and peer.locale is None and peer.time_zone is None


async def test_revoke_is_single_use_and_filters_other_owners_and_inactive_sessions(
    stores: Stores,
) -> None:
    await stores.auth.create_user(_OWNER)
    await stores.auth.create_user(_PEER)
    current = _session(1, _OWNER)
    secondary = _session(2, _OWNER)
    expired = _session(3, _OWNER, expired=True)
    outsider = _session(4, _PEER)
    for session in (current, secondary, expired, outsider):
        await stores.auth.create_session(session)
    assert await stores.accounts.list_sessions(_OWNER.id, _NOW) == [secondary, current]
    assert not await stores.accounts.revoke_session(_OWNER.id, outsider.id, _NOW)
    assert not await stores.accounts.revoke_session(_OWNER.id, expired.id, _NOW)
    results = await asyncio.gather(
        stores.accounts.revoke_session(_OWNER.id, secondary.id, _NOW),
        stores.accounts.revoke_session(_OWNER.id, secondary.id, _NOW),
    )
    assert sorted(results) == [False, True]
    assert await stores.accounts.revoke_all_sessions(_OWNER.id, _NOW, keep=current.id) == 0
    assert await stores.accounts.revoke_all_sessions(_OWNER.id, _NOW) == 1
    assert await stores.accounts.list_sessions(_OWNER.id, _NOW) == []
    assert await stores.accounts.list_sessions(_PEER.id, _NOW) == [outsider]
    events = await stores.events.list(TenantContext(_OWNER.id))
    assert [(event.type, event.payload["session_id"]) for event in events] == [
        ("session.revoked", str(secondary.id)),
        ("session.revoked", str(current.id)),
    ]
    assert await stores.events.list(TenantContext(_PEER.id)) == []


@pytest.mark.integration
async def test_audit_failure_rolls_back_revocation(account_database: Database) -> None:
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
            await super()._append_account_event(work, user_id, event_type, metadata)
            raise AuditFailure

    auth = PostgresAuthStore(account_database)
    await auth.create_user(_OWNER)
    sessions = [_session(2, _OWNER), _session(1, _OWNER)]
    for session in sessions:
        await auth.create_session(session)
    clock = FakeClock(_NOW)
    failing = PostgresAccountStore(account_database, FailingAudit(account_database, clock))
    with pytest.raises(AuditFailure):
        await failing.revoke_all_sessions(_OWNER.id, _NOW)
    assert await failing.list_sessions(_OWNER.id, _NOW) == sessions
    assert await PostgresEventLog(account_database, clock).list(TenantContext(_OWNER.id)) == []


@pytest.mark.integration
async def test_account_http_profile_and_session_revocation(
    clean_accounts: DatabaseUrls, tmp_path: Path
) -> None:
    secrets_dir = tmp_path / "secrets"
    init_secrets(secrets_dir)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_accounts.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secrets_dir,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            features=frozenset({"m1"}),
        )
    )
    app.state.login_clock = FakeClock(_NOW)
    transport = ASGITransport(app=app, client=("192.0.2.48", 12345))
    url = "https://mantle.example.test"
    password = "synthetic fresh yellow river"

    async def sign_in(client: AsyncClient, username: str) -> dict[str, str]:
        response = await client.post(
            "/v1/auth/login", json={"login": username, "password": password}
        )
        assert response.status_code == 200
        return {CSRF_HEADER: response.json()["csrf_token"]}

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=url) as owner,
        AsyncClient(transport=transport, base_url=url) as second_device,
        AsyncClient(transport=transport, base_url=url) as peer,
        asyncio.timeout(20),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(database)
        for user in (_OWNER, _PEER):
            hashed = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.create_user(replace(user, password_hash=hashed))
        assert (await owner.get("/v1/me")).status_code == 401
        csrf = await sign_in(owner, _OWNER.username)
        await sign_in(second_device, _OWNER.username)
        peer_csrf = await sign_in(peer, _PEER.username)
        profile = await owner.get("/v1/me")
        assert profile.json()["locale"] is None
        assert profile.json()["user_id"] == str(_OWNER.id)
        assert profile.headers["Cache-Control"] == "no-store"
        assert (await owner.patch("/v1/me", json={"locale": "zh-CN"})).status_code == 403
        patch = await owner.patch(
            "/v1/me", json={"locale": "zh-CN", "time_zone": "Asia/Shanghai"}, headers=csrf
        )
        assert patch.status_code == 200 and patch.json()["time_zone"] == "Asia/Shanghai"
        unknown = await owner.patch("/v1/me", json={"time_zone": "Wrong/Zone"}, headers=csrf)
        assert unknown.status_code == 422 and unknown.json()["error"]["details"] == {
            "field": "time_zone"
        }
        assert (await peer.get("/v1/me")).json()["locale"] is None

        sessions = (await owner.get("/v1/me/sessions")).json()
        assert sorted(session["current"] for session in sessions) == [False, True]
        assert all(session["client_ip_prefix"] == "192.0.2.0/24" for session in sessions)
        assert all(
            session.keys().isdisjoint({"token_hash", "csrf_hash", "browser_binding_hash"})
            for session in sessions
        )
        foreign = (await peer.get("/v1/me/sessions")).json()[0]["id"]
        assert (await owner.delete(f"/v1/me/sessions/{foreign}", headers=csrf)).status_code == 404
        other = next(session["id"] for session in sessions if not session["current"])
        assert (await owner.delete(f"/v1/me/sessions/{other}", headers=csrf)).status_code == 204
        assert (await second_device.get("/v1/me")).status_code == 401

        await sign_in(second_device, _OWNER.username)
        keep = await owner.delete("/v1/me/sessions?keep_current=true", headers=csrf)
        assert keep.status_code == 204 and "set-cookie" not in keep.headers
        assert (await second_device.get("/v1/me")).status_code == 401
        assert (await owner.get("/v1/me")).status_code == 200
        assert (await peer.get("/v1/me")).status_code == 200
        await sign_in(second_device, _OWNER.username)
        all_ = await owner.delete("/v1/me/sessions", headers=csrf)
        assert all_.status_code == 204 and "Max-Age=0" in all_.headers["set-cookie"]
        assert owner.cookies.get(SESSION_COOKIE) is None
        assert (await second_device.get("/v1/me")).status_code == 401
        assert (await owner.get("/v1/me")).status_code == 401

        assert (await peer.post("/v1/auth/logout")).status_code == 403
        assert (await peer.post("/v1/auth/logout", headers=peer_csrf)).status_code == 204
        assert (await peer.get("/v1/me")).status_code == 401
        assert (await peer.post("/v1/auth/logout")).status_code == 204

        await auth.update_user(_PEER.id, {"mfa_enabled": True})
        pending_csrf = await sign_in(peer, _PEER.username)
        denied = await peer.get("/v1/me")
        assert denied.status_code == 401 and denied.json()["error"]["code"] == "mfa_required"
        assert (await peer.post("/v1/auth/logout", headers=pending_csrf)).status_code == 204
