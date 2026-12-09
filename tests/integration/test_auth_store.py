"""Contract tests for the authentication store: the fake and PostgreSQL must agree."""

import ast
import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.auth_fakes import InMemoryAuthStore
from mantle.substrate.auth_protocol import (
    AuthStore,
    ChallengeRecord,
    CredentialRecord,
    DuplicateUser,
    EmailChallengeResult,
    SessionRecord,
    UserRecord,
)
from mantle.substrate.database import Database

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
AUTH_TABLES = (
    "users",
    "login_sessions",
    "credentials",
    "one_time_tokens",
    "slider_challenges",
    "passkey_challenges",
    "rate_buckets",
)


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def _user(number: int, name: str) -> UserRecord:
    return UserRecord(
        id=UUID(int=number),
        username=name,
        email=f"{name}@example.test",
        password_hash="hash",
        status="active",
        created_at=NOW + timedelta(seconds=number),
    )


def _session(number: int, user_id: UUID, *, seen: datetime = NOW) -> SessionRecord:
    return SessionRecord(
        id=UUID(int=1000 + number),
        user_id=user_id,
        token_hash=_digest(f"session-{number}"),
        csrf_hash=_digest(f"csrf-{number}"),
        created_at=NOW,
        last_seen_at=seen,
        idle_expires_at=NOW + timedelta(days=14),
        absolute_expires_at=NOW + timedelta(days=30),
        client_ip=ip_address("192.0.2.10"),
    )


def _truncate(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute(
            "TRUNCATE " + ", ".join(f"auth.{table}" for table in AUTH_TABLES) + " CASCADE"
        )


@pytest.fixture
async def auth_database(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    _truncate(migrated_database)
    database = await Database.open(migrated_database.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()
        _truncate(migrated_database)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> AuthStore:
    if request.param == "postgres":
        return PostgresAuthStore(request.getfixturevalue("auth_database"))
    return InMemoryAuthStore()


async def test_users_are_unique_ignoring_case_and_found_by_either_login(store: AuthStore) -> None:
    alice = _user(1, "Alice")
    await store.create_user(alice)
    with pytest.raises(DuplicateUser) as duplicate:
        await store.create_user(_user(2, "alice"))
    assert duplicate.value.field == "username"
    with pytest.raises(DuplicateUser) as duplicate:
        await store.create_user(
            UserRecord(
                id=UUID(int=3),
                username="other",
                email="ALICE@example.test",
                password_hash="hash",
                status="active",
                created_at=NOW,
            )
        )
    assert duplicate.value.field == "email"
    assert await store.user_by_login("ALICE") == alice
    assert await store.user_by_login("alice@EXAMPLE.test") == alice
    assert await store.user_by_login("nobody") is None
    await store.update_user(alice.id, {"status": "suspended", "mfa_enabled": True})
    updated = await store.user_by_id(alice.id)
    assert updated is not None and (updated.status, updated.mfa_enabled) == ("suspended", True)
    with pytest.raises(ValueError):
        await store.update_user(alice.id, {"username": "mallory"})


async def test_failed_logins_lock_and_reset(store: AuthStore) -> None:
    user = _user(1, "carol")
    await store.create_user(user)
    lock_until = NOW + timedelta(minutes=15)
    counts = [await store.record_failed_login(user.id, 3, lock_until) for _ in range(3)]
    assert counts == [1, 2, 3]
    locked = await store.user_by_id(user.id)
    assert locked is not None and locked.locked_until == lock_until
    await store.reset_failed_logins(user.id)
    reset = await store.user_by_id(user.id)
    assert reset is not None and (reset.failed_logins, reset.locked_until) == (0, None)


async def test_sessions_are_listed_updated_and_revoked_per_user(store: AuthStore) -> None:
    alice, bob = _user(1, "alice"), _user(2, "bob")
    for user in (alice, bob):
        await store.create_user(user)
    first = _session(1, alice.id, seen=NOW)
    second = _session(2, alice.id, seen=NOW + timedelta(minutes=1))
    bobs = _session(3, bob.id)
    for session in (first, second, bobs):
        await store.create_session(session)
    assert await store.session_by_token_hash(first.token_hash) == first
    assert [s.id for s in await store.list_sessions(alice.id, NOW)] == [second.id, first.id]
    assert not await store.revoke_session(alice.id, bobs.id, NOW)
    assert await store.revoke_session(alice.id, first.id, NOW)
    assert not await store.revoke_session(alice.id, first.id, NOW)
    await store.update_session(second.id, {"step_up_at": NOW})
    refreshed = await store.session_by_token_hash(second.token_hash)
    assert refreshed is not None and refreshed.step_up_at == NOW
    assert await store.revoke_user_sessions(alice.id, NOW, keep=second.id) == 0
    assert await store.revoke_user_sessions(alice.id, NOW) == 1
    assert await store.list_sessions(alice.id, NOW) == []
    assert [s.id for s in await store.list_sessions(bob.id, NOW)] == [bobs.id]
    assert await store.list_sessions(bob.id, NOW + timedelta(days=15)) == []


async def test_credentials_and_single_use_codes(store: AuthStore) -> None:
    user = _user(1, "dave")
    await store.create_user(user)
    totp = CredentialRecord(
        id=UUID(int=50),
        user_id=user.id,
        kind="totp",
        created_at=NOW,
        secret=b"ciphertext",
        key_version="k1",
        public_data={"last_step": 7},
    )
    code = CredentialRecord(
        id=UUID(int=51), user_id=user.id, kind="recovery_code", created_at=NOW, secret=b"h"
    )
    await store.add_credential(totp)
    await store.add_credential(code)
    assert await store.credentials(user.id, "totp") == [totp]
    await store.update_credential(totp.id, {"public_data": {"last_step": 9}, "confirmed_at": NOW})
    (updated,) = await store.credentials(user.id, "totp")
    assert (updated.public_data, updated.confirmed_at) == ({"last_step": 9}, NOW)
    assert await store.use_credential_once(user.id, code.id, NOW)
    assert not await store.use_credential_once(user.id, code.id, NOW)
    assert await store.delete_credentials(user.id, "recovery_code") == 1
    assert await store.credentials(user.id, "recovery_code") == []


async def test_one_time_links_are_single_use_and_expire(store: AuthStore) -> None:
    user = _user(1, "erin")
    await store.create_user(user)
    expires = NOW + timedelta(minutes=30)
    await store.create_one_time(UUID(int=60), user.id, "verify_email", _digest("a"), NOW, expires)
    await store.create_one_time(UUID(int=61), user.id, "reset_password", _digest("b"), NOW, expires)
    assert await store.consume_one_time("reset_password", _digest("a"), NOW) is None
    assert await store.consume_one_time("verify_email", _digest("a"), NOW) == user.id
    assert await store.consume_one_time("verify_email", _digest("a"), NOW) is None
    assert await store.consume_one_time("reset_password", _digest("b"), expires) is None


async def test_slider_challenges_allow_one_bound_attempt(store: AuthStore) -> None:
    challenge = ChallengeRecord(
        UUID(int=70), _digest("browser"), 120, NOW, NOW + timedelta(minutes=2)
    )
    await store.create_challenge(challenge)
    assert await store.take_challenge(challenge.id, _digest("other"), NOW) is None
    assert await store.take_challenge(challenge.id, _digest("browser"), NOW) == challenge
    assert await store.take_challenge(challenge.id, _digest("browser"), NOW) is None
    await store.finish_challenge(challenge.id, True, "accepted")
    late = ChallengeRecord(UUID(int=71), _digest("browser"), 10, NOW, NOW + timedelta(minutes=2))
    await store.create_challenge(late)
    assert await store.take_challenge(late.id, _digest("browser"), NOW + timedelta(hours=1)) is None


async def test_email_fallback_atomically_replaces_one_browser_bound_challenge(
    store: AuthStore,
) -> None:
    binding = _digest("browser")
    original = ChallengeRecord(UUID(int=74), binding, 120, NOW, NOW + timedelta(minutes=2))
    alternatives = [
        ChallengeRecord(UUID(int=number), binding, 0, NOW, NOW + timedelta(minutes=10))
        for number in (75, 76)
    ]
    await store.create_challenge(original)
    wrong_browser = ChallengeRecord(
        UUID(int=77), _digest("other"), 0, NOW, alternatives[0].expires_at
    )

    async def replace(replacement: ChallengeRecord) -> EmailChallengeResult:
        return await store.replace_with_email_challenge(
            original.id,
            replacement,
            quota_key="slider:email:recipient",
            quota_window=NOW,
            quota_limit=1,
        )

    assert await replace(wrong_browser) == "unavailable"
    replaced = await asyncio.gather(*(replace(alternative) for alternative in alternatives))
    assert sorted(replaced) == ["replaced", "unavailable"]
    assert await store.take_challenge(original.id, binding, NOW) is None
    winner = alternatives[replaced.index("replaced")]
    loser = alternatives[replaced.index("unavailable")]
    assert await store.take_challenge(loser.id, binding, NOW) is None
    assert await store.take_challenge(winner.id, binding, NOW) == winner
    assert await store.take_challenge(winner.id, binding, NOW) is None


async def test_email_quota_preserves_the_visual_challenge_on_concurrent_rejection(
    store: AuthStore,
) -> None:
    originals = [
        ChallengeRecord(UUID(int=number), _digest("browser"), 120, NOW, NOW + timedelta(minutes=2))
        for number in (78, 79)
    ]
    for original in originals:
        await store.create_challenge(original)

    async def replace(original: ChallengeRecord) -> EmailChallengeResult:
        replacement = ChallengeRecord(
            UUID(int=original.id.int + 10),
            original.binding_hash,
            0,
            NOW,
            NOW + timedelta(minutes=10),
        )
        return await store.replace_with_email_challenge(
            original.id,
            replacement,
            quota_key="slider:email:recipient",
            quota_window=NOW,
            quota_limit=1,
        )

    outcomes = await asyncio.gather(*(replace(original) for original in originals))
    assert sorted(outcomes) == ["rate_limited", "replaced"]
    rejected = originals[outcomes.index("rate_limited")]
    accepted = originals[outcomes.index("replaced")]
    assert await store.take_challenge(rejected.id, rejected.binding_hash, NOW) == rejected
    assert await store.take_challenge(accepted.id, accepted.binding_hash, NOW) is None
    assert await store.hit("slider:email:recipient", NOW) == 2


async def test_throttling_counts_per_key_and_window(store: AuthStore) -> None:
    assert [await store.hit("ip:192.0.2.1", NOW) for _ in range(3)] == [1, 2, 3]
    assert await store.hit("ip:192.0.2.1", NOW + timedelta(minutes=15)) == 1
    assert await store.hit("user:alice", NOW) == 1
    await store.purge_expired(NOW + timedelta(days=2))
    assert await store.hit("ip:192.0.2.1", NOW) == 1


@pytest.mark.integration
async def test_concurrent_throttle_hits_are_all_counted(auth_database: Database) -> None:
    store = PostgresAuthStore(auth_database)
    counts = await asyncio.gather(*(store.hit("ip:race", NOW) for _ in range(8)))
    assert sorted(counts) == list(range(1, 9))


@pytest.mark.integration
def test_catalog_grants_only_the_listed_auth_privileges(migrated_database: DatabaseUrls) -> None:
    expected = {
        "users": {"SELECT", "INSERT", "UPDATE"},
        "login_sessions": {"SELECT", "INSERT", "UPDATE"},
        "credentials": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "one_time_tokens": {"SELECT", "INSERT", "UPDATE"},
        "slider_challenges": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "passkey_challenges": {"SELECT", "INSERT", "DELETE"},
        "rate_buckets": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    }
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'auth'"
            ).fetchall()
        }
        assert tables == set(expected)
        grants: dict[str, set[str]] = {}
        for table, privilege in connection.execute(
            "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee = 'mantle_app' AND table_schema = 'auth'"
        ).fetchall():
            grants.setdefault(table, set()).add(privilege)
        assert grants == expected


def test_only_the_auth_store_references_the_auth_schema() -> None:
    allowed = ROOT / "src" / "mantle" / "substrate" / "auth.py"
    offenders = []
    for path in sorted((ROOT / "src" / "mantle").rglob("*.py")):
        if path == allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if any(f"auth.{table}" in node.value for table in AUTH_TABLES):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []
