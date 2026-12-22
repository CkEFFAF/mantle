"""Managed users, invitations, and instance policy against both stores."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from mantle.auth.fakes import RecordingMailer
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE, session_digest
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.principal import Grant
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.admin_protocol import InstanceAdmin
from mantle.substrate.auth import PostgresAuthStore, PostgresManagementStore, PostgresTokenStore
from mantle.substrate.auth_fakes import (
    InMemoryAuthStore,
    InMemoryManagementStore,
    InMemoryTokenStore,
)
from mantle.substrate.auth_protocol import (
    AdminSession,
    AuthStore,
    CredentialRecord,
    ManagementDenied,
    ManagementStore,
    RecoveryLink,
    SessionRecord,
    TokenDraft,
    TokenInfo,
    TokenStore,
    UserRecord,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog

ADMIN = UUID(int=1_151_001)
MEMBER = UUID(int=1_151_002)
AWAITING = UUID(int=1_151_003)
ADMIN_TENANT = TenantContext(ADMIN)
MEMBER_TENANT = TenantContext(MEMBER)
BASE_URL = "https://mantle.example.test"


def _clean(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a15_'")
        connection.execute(
            "DELETE FROM public.idempotency_keys WHERE owner_id = ANY(%s)",
            ([ADMIN, MEMBER, AWAITING],),
        )
        connection.execute("DELETE FROM admin.invite_codes")
        connection.execute("UPDATE admin.instance_settings SET settings = '{}', version = 1")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_management(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _clean(migrated_database)
    try:
        yield migrated_database
    finally:
        _clean(migrated_database)


@pytest.fixture
async def management_db(clean_management: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_management.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    manager: ManagementStore
    instance: InstanceAdmin
    tokens: TokenStore
    events: EventLog
    now: datetime


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        database = request.getfixturevalue("management_db")
        events = PostgresEventLog(database, clock)
        return Stores(
            PostgresAuthStore(database),
            PostgresManagementStore(database, events),
            PostgresInstanceAdmin(database),
            PostgresTokenStore(database, events),
            events,
            clock.now(),
        )
    auth = InMemoryAuthStore()
    instance = InMemoryInstanceAdmin(clock)
    events_fake = InMemoryEventLog(clock)
    tokens = InMemoryTokenStore(auth, instance, events_fake)
    manager = InMemoryManagementStore(auth, instance, events_fake, tokens)
    return Stores(auth, manager, instance, tokens, events_fake, clock.now())


def _account(user_id: UUID, now: datetime) -> UserRecord:
    label = {ADMIN: "admin", MEMBER: "member", AWAITING: "awaiting"}[user_id]
    return UserRecord(
        user_id,
        f"a15_{label}",
        f"a15-{label}@example.test",
        "fixture",
        "pending_approval" if user_id == AWAITING else "active",
        now,
        is_admin=user_id == ADMIN,
    )


def _session(user_id: UUID, now: datetime, number: int = 0) -> SessionRecord:
    key = UUID(int=user_id.int + 100 + number * 10)
    return SessionRecord(
        key,
        user_id,
        sha256(key.bytes).digest(),
        b"c" * 32,
        now,
        now,
        now + timedelta(hours=1),
        now + timedelta(hours=2),
        step_up_at=now,
    )


def _pat(session: SessionRecord, now: datetime, number: int = 0) -> TokenDraft:
    return TokenDraft(
        TokenInfo(
            UUID(int=1_152_001 + number),
            "fixture reader",
            ("APATXXXX", "BPATXXXX")[number],
            now,
            now + timedelta(days=1),
        ),
        session.id,
        b"h" * 32,
        "a001b002",
        ((UUID(int=1_153_001 + number), Grant(f"user:{session.user_id}", ("account.read",))),),
    )


async def _seed(auth: AuthStore, instance: InstanceAdmin, now: datetime) -> AdminSession:
    for user_id in (ADMIN, MEMBER, AWAITING):
        await auth.create_user(_account(user_id, now))
    assert await instance.claim_first_admin(ADMIN)
    for user_id in (ADMIN, MEMBER):
        await auth.create_session(_session(user_id, now))
    return AdminSession(ADMIN_TENANT, _session(ADMIN, now).id, now)


async def test_manager_settings_invite_and_role_contract(stores: Stores) -> None:
    actor = await _seed(stores.auth, stores.instance, stores.now)
    version = (await stores.manager.settings(actor)).settings_version
    updated = await stores.manager.update_settings(actor, version, {"registration_mode": "open"})
    assert updated.settings_version == version + 1 and updated.registration_mode == "open"
    with pytest.raises(ManagementDenied, match="version_conflict"):
        await stores.manager.update_settings(actor, version, {"registration_mode": "closed"})
    with pytest.raises(ManagementDenied, match="forbidden"):
        await stores.manager.settings(
            AdminSession(MEMBER_TENANT, _session(MEMBER, stores.now).id, stores.now)
        )
    late = replace(actor, now=stores.now + timedelta(minutes=11))
    with pytest.raises(ManagementDenied, match="step_up_required"):
        await stores.manager.update_settings(
            late, updated.settings_version, {"registration_mode": "invite"}
        )

    expire = stores.now + timedelta(days=1)
    first = await stores.manager.issue_invite(actor, UUID(int=71), b"a" * 32, expire)
    second = await stores.manager.issue_invite(actor, UUID(int=72), b"b" * 32, expire)
    assert await stores.manager.list_invites(actor, 1, None) == [second]
    assert await stores.manager.list_invites(actor, 10, second.id) == [first]
    assert await stores.instance.consume_invite(b"a" * 32, MEMBER)
    with pytest.raises(ManagementDenied, match="not_found"):
        await stores.manager.revoke_invite(actor, first.id)
    await stores.manager.revoke_invite(actor, second.id)
    assert not await stores.instance.consume_invite(b"b" * 32, AWAITING)
    events = await stores.events.list(ADMIN_TENANT)
    assert [event.type for event in events] == [
        "instance.settings_changed",
        "registration.invite_issued",
        "registration.invite_issued",
        "registration.invite_revoked",
    ]
    assert all(event.actor.id == ADMIN and event.actor.via == "session" for event in events)


async def test_administrators_share_and_give_up_the_role(stores: Stores) -> None:
    actor = await _seed(stores.auth, stores.instance, stores.now)
    seen = {
        row.id: row.last_seen_at for row in await stores.manager.list_users(actor, 5, None, None)
    }
    assert seen[ADMIN] == stores.now and seen[AWAITING] is None
    for user in (ADMIN, AWAITING):
        with pytest.raises(ManagementDenied):
            await stores.manager.change_user(actor, user, "promote")
    with pytest.raises(ManagementDenied, match="forbidden"):
        await stores.manager.change_user(actor, ADMIN, "demote")
    with pytest.raises(ManagementDenied, match="state_conflict"):
        await stores.manager.change_user(actor, MEMBER, "demote")
    await stores.manager.change_user(actor, MEMBER, "promote")
    assert (await stores.auth.user_by_id(MEMBER)).is_admin
    with pytest.raises(ManagementDenied, match="forbidden"):
        await stores.manager.change_user(actor, MEMBER, "suspend")
    await stores.manager.change_user(actor, MEMBER, "demote")
    member = await stores.auth.user_by_id(MEMBER)
    assert not member.is_admin and member.status == "active"
    events = [event.type for event in await stores.events.list(ADMIN_TENANT)]
    assert events == ["user.promoted", "user.demoted"]


async def test_manager_retires_sessions_tokens_and_factors(stores: Stores) -> None:
    now = stores.now
    actor = await _seed(stores.auth, stores.instance, now)
    with pytest.raises(ManagementDenied, match="forbidden"):
        await stores.manager.change_user(actor, ADMIN, "suspend")
    await stores.manager.change_user(actor, AWAITING, "approve")
    assert (await stores.manager.list_users(actor, 5, None, "pending_approval")) == []
    assert (await stores.auth.user_by_id(AWAITING)).approved_at == now

    await stores.auth.update_user(MEMBER, {"mfa_enabled": True})
    credential = CredentialRecord(
        UUID(int=900), MEMBER, "recovery_code", now, secret=b"f" * 32, confirmed_at=now
    )
    await stores.auth.add_credential(credential)
    token = _pat(_session(MEMBER, now), now)
    assert await stores.tokens.create_token(MEMBER_TENANT, token) == "done"
    old_link = RecoveryLink(UUID(int=901), b"u" * 32, now)
    new_link = RecoveryLink(UUID(int=902), b"v" * 32, now)
    assert await stores.manager.issue_reset(actor, MEMBER, old_link) == _account(MEMBER, now).email
    await stores.manager.issue_reset(actor, MEMBER, new_link)
    assert await stores.auth.consume_one_time("reset_password", old_link.token_hash, now) is None
    await stores.manager.change_user(actor, MEMBER, "reset_mfa")
    assert not (await stores.auth.user_by_id(MEMBER)).mfa_enabled
    assert not await stores.auth.credentials(MEMBER, "recovery_code")
    assert not await stores.auth.list_sessions(MEMBER, now)
    assert (await stores.tokens.resolve_token_prefix(token.info.prefix)).revoked_at == now
    assert await stores.auth.consume_one_time("reset_password", new_link.token_hash, now) is None

    browser = _session(MEMBER, now, 1)
    await stores.auth.create_session(browser)
    another = _pat(browser, now, 1)
    assert await stores.tokens.create_token(MEMBER_TENANT, another) == "done"
    results = await asyncio.gather(
        *(stores.manager.change_user(actor, MEMBER, "suspend") for _ in range(2)),
        return_exceptions=True,
    )
    assert results.count(None) == 1
    assert any(
        isinstance(result, ManagementDenied) and result.reason == "state_conflict"
        for result in results
    )
    await stores.manager.change_user(actor, MEMBER, "reactivate")
    assert not await stores.auth.list_sessions(MEMBER, now)
    assert await stores.tokens.authorize_token(MEMBER_TENANT, another.info.id, now) is None
    assert (await stores.tokens.resolve_token_prefix(another.info.prefix)).revoked_at == now
    await stores.manager.change_user(actor, MEMBER, "delete")
    deleted = await stores.manager.list_users(actor, 5, None, "deleted")
    assert [row.id for row in deleted] == [MEMBER] and deleted[0].deleted_at == now
    with pytest.raises(ManagementDenied, match="not_found"):
        await stores.manager.change_user(actor, MEMBER, "reactivate")
    events = await stores.events.list(ADMIN_TENANT)
    assert [event.type for event in events] == [
        "user.approved",
        "password.reset_link_issued",
        "password.reset_link_issued",
        "user.mfa_reset",
        "user.suspended",
        "user.reactivated",
        "user.deleted",
    ]
    assert events[-1].payload["user_id"] == str(MEMBER)
    assert all(event.actor.id == ADMIN for event in events)


@pytest.mark.integration
async def test_account_mutation_and_retirement_roll_back_together(management_db: Database) -> None:
    now = SystemClock().now()
    auth = PostgresAuthStore(management_db)
    events = PostgresEventLog(management_db, FakeClock(now))
    tokens = PostgresTokenStore(management_db, events)
    manager = PostgresManagementStore(management_db, events)
    actor = await _seed(auth, PostgresInstanceAdmin(management_db), now)
    token = _pat(_session(MEMBER, now), now)
    assert await tokens.create_token(MEMBER_TENANT, token) == "done"
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with management_db.tenant_transaction(MEMBER_TENANT) as connection:
            await connection.execute(
                "SELECT admin.retire_account_tokens($1, $2, $3)",
                _session(MEMBER, now).id,
                MEMBER,
                now,
            )
    with pytest.raises(RuntimeError, match="cancel lifecycle write"):
        async with management_db.unit_of_work(ADMIN_TENANT) as work:
            await manager.change_user(actor, MEMBER, "suspend", work=work)
            connection = work.connection_for(management_db, ADMIN_TENANT)
            assert await connection.fetchval(
                "SELECT current_setting('mantle.admin_token_target', true)"
            ) in ("", None)
            assert await connection.fetchval("SELECT current_setting('mantle.user_id')") == str(
                ADMIN
            )
            raise RuntimeError("cancel lifecycle write")
    assert (await auth.user_by_id(MEMBER)).status == "active"
    assert await auth.list_sessions(MEMBER, now) == [_session(MEMBER, now)]
    assert await tokens.authorize_token(MEMBER_TENANT, token.info.id, now) is not None
    assert await events.list(ADMIN_TENANT) == []


@pytest.mark.integration
async def test_management_routes_enforce_roles_and_complete_lifecycle(
    clean_management: DatabaseUrls,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = SystemClock().now()
    clock = FakeClock(now)
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_management.app),
            database_pool_min_size=1,
            database_pool_max_size=4,
            features=frozenset({"m1"}),
            public_url=BASE_URL,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            secrets_dir=secrets,
        )
    )
    app.state.login_clock = clock
    app.state.recovery_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.155", 12345))
    password = "synthetic silver river orchard"
    prefix = "/admin/v1"
    expire_at = (now + timedelta(days=1)).isoformat()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=BASE_URL) as admin,
        AsyncClient(transport=transport, base_url=BASE_URL) as member,
        AsyncClient(transport=transport, base_url=BASE_URL) as anonymous,
        asyncio.timeout(35),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(database)
        instance = PostgresInstanceAdmin(database)
        for user_id in (ADMIN, MEMBER, AWAITING):
            user = _account(user_id, now)
            hashed = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.create_user(replace(user, password_hash=hashed))
        assert await instance.claim_first_admin(ADMIN)

        async def login(client: AsyncClient, user_id: UUID, value: str = password) -> None:
            response = await client.post(
                "/v1/auth/login",
                json={
                    "login": _account(user_id, now).username,
                    "password": value,
                },
            )
            assert response.status_code == 200
            client.headers[CSRF_HEADER] = response.json()["csrf_token"]

        async def confirm(client: AsyncClient) -> None:
            response = await client.post("/v1/auth/step-up", json={"password": password})
            assert response.status_code == 204
            client.headers[CSRF_HEADER] = response.headers[CSRF_HEADER]

        await login(member, MEMBER)
        await login(admin, ADMIN)
        create = {"username": "a15_new", "email": "a15-new@example.test", "password": password}
        body_by_path = {
            ("/invites", "post"): {"expires_at": expire_at},
            ("/users", "post"): create,
            ("/settings", "patch"): {"if_version": 1, "registration_mode": "invite"},
        }
        admin_paths = {
            path: methods
            for path, methods in app.openapi()["paths"].items()
            if path.startswith(prefix + "/")
        }
        assert len(admin_paths) == 14
        for path, methods in admin_paths.items():
            target = path.replace("{user_id}", str(MEMBER)).replace(
                "{invite_id}", str(UUID(int=77))
            )
            for method in methods:
                body = body_by_path.get((path.removeprefix(prefix), method))
                assert (await anonymous.request(method, target, json=body)).status_code == 401
                assert (await member.request(method, target, json=body)).status_code == 403

        settings = (await admin.get(prefix + "/settings")).json()
        health = await admin.get(prefix + "/jobs/health")
        assert health.status_code == 200 and health.headers["Cache-Control"] == "no-store"
        assert health.json() == {"queued": 0, "running": 0, "dead_letters": 0}
        patch = {"if_version": settings["settings_version"], "registration_mode": "closed"}
        assert (await admin.patch(prefix + "/settings", json=patch)).json()["error"][
            "code"
        ] == "step_up_required"
        await confirm(admin)
        assert (
            await admin.patch(prefix + "/settings", json=patch, headers={CSRF_HEADER: "bad"})
        ).status_code == 403
        assert (await admin.patch(prefix + "/settings", json=patch)).json()[
            "registration_mode"
        ] == "closed"
        assert (await admin.patch(prefix + "/settings", json=patch)).json()["error"][
            "code"
        ] == "version_conflict"
        assert (await admin.post(prefix + f"/users/{AWAITING}/approve")).status_code == 204
        assert (await admin.post(prefix + f"/users/{AWAITING}/approve")).json()["error"][
            "code"
        ] == "state_conflict"
        assert (await admin.get(prefix + "/users?limit=0")).status_code == 422

        invite_key = {"Idempotency-Key": "a15-invite"}
        issued = await admin.post(
            prefix + "/invites", json={"expires_at": expire_at}, headers=invite_key
        )
        assert issued.status_code == 201 and issued.headers["Cache-Control"] == "no-store"
        invite = issued.json()
        replay = await admin.post(
            prefix + "/invites", json={"expires_at": expire_at}, headers=invite_key
        )
        assert replay.headers["Idempotent-Replayed"] == "true"
        assert replay.json() == {**invite, "code": None, "secret_shown": True}
        assert await instance.consume_invite(sha256(invite["code"].encode()).digest(), MEMBER)
        assert (await admin.delete(prefix + "/invites/" + invite["id"])).status_code == 404
        second = (await admin.post(prefix + "/invites", json={"expires_at": expire_at})).json()
        page = (await admin.get(prefix + "/invites", params={"limit": 1})).json()
        assert page["next_cursor"] == second["id"] and "code" not in page["items"][0]
        assert (await admin.delete(prefix + "/invites/" + second["id"])).status_code == 204

        new_user = await admin.post(
            prefix + "/users", json=create, headers={"Idempotency-Key": "a15-user"}
        )
        assert new_user.status_code == 201 and new_user.json()["status"] == "active"
        assert not new_user.json()["is_admin"] and new_user.json()["email_verified_at"] is None
        assert not {"password", "password_hash"} & new_user.json().keys()
        assert (
            await admin.post(prefix + "/users", json={**create, "is_admin": True})
        ).status_code == 422
        assert (await admin.delete(prefix + f"/users/{ADMIN}")).status_code == 403

        await confirm(member)
        token = await member.post(
            "/v1/tokens",
            json={
                "name": "Reader",
                "expires_at": expire_at,
                "grants": [{"scope_pattern": f"user:{MEMBER}", "ops": ["account.read"]}],
            },
        )
        assert token.status_code == 201
        member_token = token.json()
        cookie = session_digest(member.cookies[SESSION_COOKIE])
        assert cookie is not None
        session = await auth.session_by_token_hash(cookie)
        assert session is not None
        passkey_id = UUID(int=1_154_001)
        await auth.add_credential(
            CredentialRecord(
                passkey_id,
                MEMBER,
                "passkey",
                now,
                confirmed_at=now,
            )
        )
        tenant_routes = {
            "/v1/me/sessions/{session_id}": session.id,
            "/v1/me/passkeys/{passkey_id}": passkey_id,
            "/v1/tokens/{token_id}": UUID(member_token["id"]),
        }
        modeled = {
            path
            for path in app.openapi()["paths"]
            if path.startswith(("/v1/me/", "/v1/tokens/")) and "{" in path
        }
        assert modeled == set(tenant_routes)
        for template, identifier in tenant_routes.items():
            path = template.split("{", maxsplit=1)[0] + str(identifier)
            assert (await admin.delete(path)).status_code == 404
        assert (await admin.get("/v1/me", params={"user_id": MEMBER})).json()["user_id"] == str(
            ADMIN
        )

        member_path = prefix + f"/users/{MEMBER}"
        assert (await member.post(member_path + "/promote")).status_code == 403
        assert (await admin.post(member_path + "/promote")).status_code == 204
        assert (await admin.post(member_path + "/demote")).status_code == 204
        assert (await admin.post(prefix + f"/users/{ADMIN}/demote")).status_code == 403
        assert (await admin.post(member_path + "/suspend")).status_code == 204
        bearer = {"Authorization": f"Bearer {member_token['token']}"}
        assert (await anonymous.get("/v1/me", headers=bearer)).status_code == 401
        assert (await member.get("/v1/me")).status_code == 401
        assert (await admin.post(member_path + "/reactivate")).status_code == 204
        assert (await anonymous.get("/v1/me", headers=bearer)).status_code == 401

        assert (await admin.post(member_path + "/password-reset")).status_code == 503
        reset_key = {"Idempotency-Key": "a15-reset"}
        reset = await admin.post(member_path + "/reset-link", headers=reset_key)
        assert reset.status_code == 201
        raw = reset.json()["link"].split("#token=", maxsplit=1)[1]
        redacted = (await admin.post(member_path + "/reset-link", headers=reset_key)).json()
        assert redacted["link"] is None and redacted["secret_shown"] is True
        replacement = "synthetic city meadow trail"
        assert (
            await anonymous.post(
                "/v1/auth/password-reset/confirm", json={"token": raw, "password": replacement}
            )
        ).status_code == 204
        assert (
            await anonymous.post(
                "/v1/auth/password-reset/confirm", json={"token": raw, "password": replacement}
            )
        ).status_code == 404
        await login(member, MEMBER, replacement)

        mail = RecordingMailer()
        app.state.recovery_mailer = mail
        send_key = {"Idempotency-Key": "a15-mail"}
        assert (await admin.post(member_path + "/reset-link")).status_code == 409
        assert (
            await admin.post(member_path + "/password-reset", headers=send_key)
        ).status_code == 202
        assert (
            await admin.post(member_path + "/password-reset", headers=send_key)
        ).status_code == 202
        assert len(mail.messages) == 1 and mail.messages[0].recipient == _account(MEMBER, now).email
        assert BASE_URL + "/password-reset#token=" in mail.messages[0].text
        assert (await admin.delete(member_path)).status_code == 204
        assert (await admin.get(prefix + "/users", params={"status": "deleted"})).json()["items"][
            0
        ]["id"] == str(MEMBER)
        assert (await member.get("/v1/me")).status_code == 401
        assert (await admin.post(member_path + "/reactivate")).status_code == 404
        clock.advance(timedelta(minutes=11))
        assert (
            await admin.post(
                prefix + "/invites", json={"expires_at": expire_at}, headers=invite_key
            )
        ).status_code == 401

        audit = await PostgresEventLog(database, clock).list(ADMIN_TENANT)
        for secret in (password, invite["code"], raw, member_token["token"]):
            assert secret not in caplog.text
            assert all(secret not in str(event.payload) for event in audit)
