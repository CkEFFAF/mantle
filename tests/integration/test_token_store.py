"""Personal access token contracts and authenticated HTTP flows."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.fakes import FakeClock
from mantle.core.principal import Grant
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth import PostgresAuthStore, PostgresTokenStore
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryTokenStore
from mantle.substrate.auth_protocol import (
    AuthStore,
    SessionRecord,
    TokenDraft,
    TokenInfo,
    TokenStore,
    UserRecord,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft, EventLog
from mantle.substrate.protocol import Owner

NOW = datetime(2026, 12, 9, tzinfo=UTC)
ALICE = UserRecord(
    UUID(int=1_141_001), "a14_alice", "a14-alice@example.test", "fixture", "active", NOW
)
BOB = replace(ALICE, id=UUID(int=1_141_002), username="a14_bob", email="a14-bob@example.test")
OWNER = TenantContext(ALICE.id)
STRANGER = TenantContext(BOB.id)
ROOT = f"user:{ALICE.id}"
PROJECT = ROOT + "/project:notes"


def _clean(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'a14_'")
        connection.execute(
            "DELETE FROM public.idempotency_keys WHERE owner_id IN (%s, %s)", (ALICE.id, BOB.id)
        )
        connection.execute("DELETE FROM public.scopes WHERE id = %s", (PROJECT,))
        connection.execute("DELETE FROM auth.rate_buckets WHERE left(key, 14) = 'access-denied:'")
        connection.execute("UPDATE admin.instance_settings SET settings = '{}', version = 1")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
def clean_tokens(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _clean(migrated_database)
    try:
        yield migrated_database
    finally:
        _clean(migrated_database)


@pytest.fixture
async def token_db(clean_tokens: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean_tokens.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@dataclass(frozen=True)
class Stores:
    auth: AuthStore
    tokens: TokenStore
    events: EventLog


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(NOW)
    if request.param == "postgres":
        database = request.getfixturevalue("token_db")
        events = PostgresEventLog(database, clock)
        return Stores(PostgresAuthStore(database), PostgresTokenStore(database, events), events)
    auth = InMemoryAuthStore()
    events_fake = InMemoryEventLog(clock)
    tokens = InMemoryTokenStore(
        auth, InMemoryInstanceAdmin(clock), events_fake, writable_scope_ids=(PROJECT,)
    )
    return Stores(auth, tokens, events_fake)


def _session(user: UserRecord) -> SessionRecord:
    return SessionRecord(
        UUID(int=user.id.int + 100),
        user.id,
        sha256(user.id.bytes).digest(),
        b"c" * 32,
        NOW,
        NOW,
        NOW + timedelta(hours=1),
        NOW + timedelta(hours=2),
        step_up_at=NOW,
    )


async def _seed(auth: AuthStore) -> None:
    for user in (ALICE, BOB):
        await auth.create_user(user)
        await auth.create_session(_session(user))


def _draft(
    value: int = 1,
    *,
    user: UserRecord = ALICE,
    prefix: str = "PREFIXXX",
    scope: str = ROOT,
) -> TokenDraft:
    return TokenDraft(
        TokenInfo(UUID(int=1_142_000 + value), "test use", prefix, NOW, NOW + timedelta(days=1)),
        _session(user).id,
        b"h" * 32,
        "a001b002",
        ((UUID(int=1_143_000 + value), Grant(scope, ("account.read",))),),
    )


def _denial(tenant: TenantContext) -> EventDraft:
    return EventDraft(
        owner=Owner.user(tenant.user_id),
        actor=EventActor("user", tenant.user_id, "pat"),
        type="access.denied",
        payload={"operation": "account.read", "reason": "scope_forbidden"},
    )


async def test_token_queries_respect_owner_and_revoke_once(stores: Stores) -> None:
    await _seed(stores.auth)
    store = stores.tokens
    draft = _draft()
    token_id = draft.info.id
    assert await store.create_token(STRANGER, draft) == "unauthenticated"
    assert await store.create_token(OWNER, draft) == "done"
    assert (
        await store.create_token(STRANGER, _draft(2, user=BOB, scope=f"user:{BOB.id}"))
        == "prefix_conflict"
    )
    lookup = await store.resolve_token_prefix(draft.info.prefix)
    assert lookup is not None and lookup.id == token_id and lookup.owner_id == ALICE.id
    assert await store.list_tokens(STRANGER, before=None, limit=10) == []
    assert await store.authorize_token(STRANGER, token_id, NOW) is None
    assert await store.revoke_token(STRANGER, token_id, _session(BOB).id, NOW) == "not_found"
    await store.touch_token(STRANGER, token_id, NOW)
    await store.record_access_denied(STRANGER, token_id, _denial(STRANGER), NOW)
    assert await stores.events.list(STRANGER) == []
    own = await store.authorize_token(OWNER, token_id, NOW)
    assert own is not None and own.last_used_at is None
    assert own.grants == tuple(grant for _, grant in draft.grants)

    await store.touch_token(OWNER, token_id, NOW)
    await store.touch_token(OWNER, token_id, NOW + timedelta(seconds=30))
    listed = await store.list_tokens(OWNER, before=None, limit=10)
    assert len(listed) == 1 and listed[0].info.last_used_at == NOW
    for _ in range(2):
        await store.record_access_denied(OWNER, token_id, _denial(OWNER), NOW)
    revoked = await asyncio.gather(
        *(store.revoke_token(OWNER, token_id, _session(ALICE).id, NOW) for _ in range(2))
    )
    assert sorted(revoked) == ["done", "not_found"]
    assert await store.authorize_token(OWNER, token_id, NOW) is None
    assert (await store.list_tokens(OWNER, before=None, limit=10))[0].info.revoked_at == NOW
    audit = await stores.events.list(OWNER)
    assert [event.type for event in audit] == ["token.created", "access.denied", "token.revoked"]


@pytest.mark.integration
async def test_prefix_lookup_is_narrow_and_token_writes_roll_back(
    token_db: Database, clean_tokens: DatabaseUrls
) -> None:
    await _seed(PostgresAuthStore(token_db))
    events = PostgresEventLog(token_db, FakeClock(NOW))
    store = PostgresTokenStore(token_db, events)
    draft = _draft()
    with pytest.raises(RuntimeError, match="cancel write"):
        async with token_db.unit_of_work(OWNER) as work:
            assert await store.create_token(OWNER, draft, work=work) == "done"
            raise RuntimeError("cancel write")
    assert await store.resolve_token_prefix(draft.info.prefix) is None
    assert await events.list(OWNER) == []

    assert await store.create_token(OWNER, _draft(2, scope=PROJECT)) == "scope_forbidden"
    async with token_db.tenant_transaction(OWNER) as connection:
        await connection.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) VALUES ($1, 'user', $2, 'project')",
            PROJECT,
            ALICE.id,
        )
    draft = _draft(scope=PROJECT + "/**")
    assert await store.create_token(OWNER, draft) == "done"
    async with token_db.unscoped_transaction() as connection:
        assert await connection.fetchval("SELECT count(id) FROM public.access_tokens") == 0
        assert await connection.fetchval("SELECT count(*) FROM public.token_grants") == 0
        exact = await connection.fetchrow(
            "SELECT * FROM public.mantle_resolve_token($1)", draft.info.prefix
        )
        assert exact is not None and exact["secret_hash"] == draft.secret_hash
        assert set(exact.keys()) == {
            "id",
            "owner_id",
            "secret_hash",
            "key_id",
            "expires_at",
            "revoked_at",
            "kind",
        }
        assert (
            await connection.fetchrow(
                "SELECT * FROM public.mantle_resolve_token($1)", draft.info.prefix[:-1]
            )
            is None
        )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with token_db.tenant_transaction(OWNER) as connection:
            await connection.fetchval("SELECT secret_hash FROM public.access_tokens")
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        async with token_db.tenant_transaction(STRANGER) as connection:
            await connection.execute(
                """
                INSERT INTO public.token_grants (id, owner_kind, owner_id, token_id, scope_pattern, ops, confirm)
                VALUES ($1, 'user', $2, $3, $4, ARRAY['account.read'], 'never')
                """,
                UUID(int=1_144_001),
                BOB.id,
                draft.info.id,
                f"user:{BOB.id}",
            )
    with psycopg.connect(psycopg_url(clean_tokens.owner)) as owner:
        assert owner.execute("SELECT count(*) FROM public.access_tokens").fetchone() == (0,)
    with psycopg.connect(psycopg_url(clean_tokens.backup)) as backup:
        granted = backup.execute(
            "SELECT has_function_privilege(current_user, 'public.mantle_resolve_token(text)', 'EXECUTE')"
        ).fetchone()
        assert granted == (False,)


@pytest.mark.integration
async def test_gateway_personal_access_token_lifecycle(
    clean_tokens: DatabaseUrls,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(
            database_url=SecretStr(clean_tokens.app),
            database_pool_min_size=1,
            database_pool_max_size=4,
            features=frozenset({"m1"}),
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            secrets_dir=secrets,
        )
    )
    clock = FakeClock(NOW)
    app.state.login_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.144", 12345))
    base_url = "https://mantle.example.test"
    password = "synthetic green river library"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=base_url) as owner,
        AsyncClient(transport=transport, base_url=base_url) as other,
        AsyncClient(transport=transport, base_url=base_url) as api,
        asyncio.timeout(25),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(database)
        for user in (ALICE, BOB):
            hashed = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.create_user(replace(user, password_hash=hashed))

        path = "/v1/tokens"
        assert (await api.get(path)).status_code == 401
        for browser, user in ((owner, ALICE), (other, BOB)):
            signed = await browser.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            assert signed.status_code == 200
            browser.headers[CSRF_HEADER] = signed.json()["csrf_token"]

        body = {
            "name": "Development reader",
            "expires_at": (NOW + timedelta(days=1)).isoformat(),
            "grants": [{"scope_pattern": ROOT, "ops": ["account.read"]}],
        }
        assert (await owner.post(path, json=body)).json()["error"]["code"] == "step_up_required"
        stepped = await owner.post("/v1/auth/step-up", json={"password": password})
        assert stepped.status_code == 204
        owner.headers[CSRF_HEADER] = stepped.headers[CSRF_HEADER]
        stale = await owner.post(path, json=body, headers={CSRF_HEADER: "incorrect"})
        assert stale.status_code == 403
        forbidden = await owner.post(
            path,
            json={
                **body,
                "grants": [{"scope_pattern": f"user:{BOB.id}/**", "ops": ["account.read"]}],
            },
        )
        assert (
            forbidden.status_code == 403 and forbidden.json()["error"]["code"] == "scope_forbidden"
        )

        idem = {"Idempotency-Key": "create-pat"}
        requests = await asyncio.gather(
            *(owner.post(path, json=body, headers=idem) for _ in range(2))
        )
        created = [
            response
            for response in requests
            if response.status_code == 201 and response.json()["token"]
        ]
        assert len(created) == 1 and all(
            response.status_code in (201, 409) for response in requests
        )
        first = created[0].json()
        assert created[0].headers["Cache-Control"] == "no-store"
        assert first["token"].startswith("mtl_pat_" + first["prefix"] + "_")
        replay = await owner.post(path, json=body, headers=idem)
        assert replay.status_code == 201 and replay.headers["Idempotent-Replayed"] == "true"
        assert replay.json() == {**first, "token": None, "secret_shown": True}
        mismatch = await owner.post(path, json={**body, "name": "Another reader"}, headers=idem)
        assert mismatch.status_code == 422
        bearer = {"Authorization": f"Bearer {first['token']}"}
        profile = await api.get("/v1/me", headers=bearer)
        assert profile.status_code == 200 and profile.json()["user_id"] == str(ALICE.id)
        assert (await api.get(path, headers=bearer)).status_code == 401
        assert (await api.get("/v1/me/sessions", headers=bearer)).status_code == 401
        assert (await api.post(path, json=body, headers={**bearer, **idem})).status_code == 401
        assert (await api.patch("/v1/me", json={"locale": "en"}, headers=bearer)).status_code == 401
        assert (
            await owner.get("/v1/me", headers={"Authorization": "Bearer invalid"})
        ).status_code == 401
        assert (await owner.get("/v1/me", headers=list(bearer.items()) * 2)).status_code == 401

        denied = await owner.post(
            path,
            json={
                **body,
                "name": "Approval required",
                "grants": [{"scope_pattern": ROOT, "ops": ["account.read"], "confirm": "always"}],
            },
        )
        assert denied.status_code == 201
        limited_bearer = {"Authorization": f"Bearer {denied.json()['token']}"}
        for _ in range(2):
            blocked = await api.get("/v1/me", headers=limited_bearer)
            assert (
                blocked.status_code == 403
                and blocked.json()["error"]["code"] == "approval_required"
            )
        assert (await other.get(path)).json() == {"items": [], "next_cursor": None}
        target = path + "/" + first["id"]
        assert (await other.delete(target)).status_code == 404
        page = (await owner.get(path + "?limit=1")).json()
        assert len(page["items"]) == 1 and page["next_cursor"] == denied.json()["id"]
        following = (
            await owner.get(path, params={"limit": 1, "cursor": page["next_cursor"]})
        ).json()
        assert following["items"][0]["id"] == first["id"]
        assert following["items"][0]["last_used_at"] == NOW.isoformat().replace("+00:00", "Z")
        assert "token" not in following["items"][0] and following["next_cursor"] is None

        admin = PostgresInstanceAdmin(database)
        policy = await admin.registration_policy()
        assert (
            await admin.update_settings(policy.settings_version, {"mfa_required": "all"})
            is not None
        )
        assert (await api.get("/v1/me", headers=bearer)).status_code == 401
        policy = await admin.registration_policy()
        assert (
            await admin.update_settings(policy.settings_version, {"mfa_required": "none"})
            is not None
        )
        clock.advance(timedelta(minutes=11))
        assert (await owner.post(path, json=body, headers=idem)).status_code == 401
        delete_key = {"Idempotency-Key": "revoke-pat"}
        assert (await owner.delete(target, headers=delete_key)).status_code == 204
        assert (await api.delete(target, headers={**bearer, **delete_key})).status_code == 401
        assert (await owner.delete(target, headers=delete_key)).headers[
            "Idempotent-Replayed"
        ] == "true"
        assert (await api.get("/v1/me", headers=bearer)).status_code == 401
        audit = await PostgresEventLog(database, clock).list(OWNER)
        assert sum(event.type == "access.denied" for event in audit) == 1
        assert sum(event.type == "token.created" for event in audit) == 2
        assert sum(event.type == "token.revoked" for event in audit) == 1
        for secret in (first["token"], denied.json()["token"], password):
            assert secret not in caplog.text
            assert all(secret not in str(event.payload) for event in audit)
