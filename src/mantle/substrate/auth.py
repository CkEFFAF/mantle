"""PostgreSQL implementation of the authentication store (the ``auth`` schema).

This is the only module that may reference the ``auth`` schema in SQL.
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from hmac import compare_digest
from typing import Any, Literal, cast
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.principal import Grant
from mantle.core.tenancy import TenantContext

from .admin import PostgresInstanceAdmin
from .admin_protocol import Invite, RegistrationPolicy, requires_mfa
from .auth_protocol import (
    CREDENTIAL_UPDATABLE,
    LOGIN_IP_LIMIT,
    LOGIN_LOCK_AFTER,
    LOGIN_SLIDER_AFTER,
    LOGIN_WINDOW,
    SESSION_IDLE,
    SESSION_TOUCH_INTERVAL,
    SESSION_UPDATABLE,
    TOKEN_TOUCH_INTERVAL,
    USER_UPDATABLE,
    AccountProfile,
    AdminSession,
    ChallengeRecord,
    ClientAddress,
    ClosureOutcome,
    CredentialKind,
    CredentialRecord,
    DuplicateUser,
    EmailChallengeResult,
    LoginCommit,
    LoginFailure,
    LoginThrottle,
    LoginWindow,
    ManagedUser,
    ManagementAction,
    ManagementDenied,
    MfaResult,
    OneTimePurpose,
    PasskeyAssertion,
    PasskeyChallenge,
    PasskeyLoginCommit,
    PasskeyPurpose,
    ProfileChanges,
    RecoveryLink,
    RecoveryStatus,
    RegistrationDraft,
    RegistrationForbidden,
    SecondFactorUse,
    SessionIdentity,
    SessionRecord,
    StepUpProof,
    TokenAuthorization,
    TokenDraft,
    TokenInfo,
    TokenListing,
    TokenLookup,
    TokenWriteResult,
    UnknownTimeZone,
    UserRecord,
    UserStatus,
    account_change,
    check_fields,
    check_managed_user,
    login_audit,
    recent_step_up,
    same_account_credentials,
    same_totp_setup,
    valid_totp_setup,
)
from .database import Connection, Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .events_protocol import EventDraft, account_event, management_event
from .nightly_protocol import PAGE, Night
from .protocol import InvalidUnitOfWork, UnitOfWork, validate_scope_limit
from .registry import tenant_query

_USER_COLUMNS = (
    "id, username, email, password_hash, status, created_at, is_admin, email_verified_at, "
    "approved_at, failed_logins, locked_until, mfa_enabled"
)
_MANAGED_COLUMNS = (
    "id, username, email, status, is_admin, created_at, email_verified_at, approved_at, "
    "mfa_enabled, deleted_at"
)
_SESSION_COLUMNS = (
    "id, user_id, token_hash, csrf_hash, created_at, last_seen_at, idle_expires_at, "
    "absolute_expires_at, step_up_at, mfa_pending, revoked_at, user_agent, client_ip, "
    "browser_binding_hash"
)
_CREDENTIAL_COLUMNS = (
    "id, user_id, kind, created_at, label, secret, key_version, public_data, confirmed_at, "
    "last_used_at, used_at"
)
# Fixed SQL for each permitted column, so no statement is ever assembled from input.
_SET_USER = {
    name: f"UPDATE auth.users SET {name} = $2, updated_at = now() WHERE id = $1"
    for name in USER_UPDATABLE
}
_SET_SESSION = {
    name: f"UPDATE auth.login_sessions SET {name} = $2 WHERE id = $1" for name in SESSION_UPDATABLE
}
_SET_CREDENTIAL = {
    name: f"UPDATE auth.credentials SET {name} = $2 WHERE id = $1" for name in CREDENTIAL_UPDATABLE
}

_INSERT_USER = (
    f"INSERT INTO auth.users ({_USER_COLUMNS}) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)"
)
_USER_BY_ID = f"SELECT {_USER_COLUMNS} FROM auth.users WHERE id = $1"
_LOCK_USER = f"SELECT {_USER_COLUMNS} FROM auth.users WHERE id = $1 FOR UPDATE"
_USER_BY_LOGIN = (
    f"SELECT {_USER_COLUMNS} FROM auth.users "
    "WHERE username = $1::text::public.citext OR email = $1::text::public.citext"
)
_LIST_USERS = f"SELECT {_USER_COLUMNS} FROM auth.users ORDER BY created_at, id LIMIT $1"
_PROFILE_COLUMNS = (
    "id AS user_id, username, email, email_verified_at, is_admin, mfa_enabled, locale, time_zone, "
    "delete_after"
)
_PROFILE = f"SELECT {_PROFILE_COLUMNS} FROM auth.users WHERE id = $1 AND status = 'active'"
_UPDATE_PROFILE = f"""
    UPDATE auth.users SET
      locale = CASE WHEN $2 THEN $3 ELSE locale END,
      time_zone = CASE WHEN $4 THEN $5 ELSE time_zone END,
      updated_at = $6
    WHERE id = $1 AND status = 'active'
    RETURNING {_PROFILE_COLUMNS}
"""
_INSERT_SESSION = (
    f"INSERT INTO auth.login_sessions ({_SESSION_COLUMNS}) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)"
)
_SESSION_BY_HASH = f"SELECT {_SESSION_COLUMNS} FROM auth.login_sessions WHERE token_hash = $1"
_LOCK_SESSION = (
    f"SELECT {_SESSION_COLUMNS} FROM auth.login_sessions WHERE id = $1 AND user_id = $2 FOR UPDATE"
)
_LIST_SESSIONS = (
    f"SELECT {_SESSION_COLUMNS} FROM auth.login_sessions WHERE user_id = $1 "
    "AND revoked_at IS NULL AND idle_expires_at > $2 AND absolute_expires_at > $2 "
    "ORDER BY last_seen_at DESC, id DESC"
)
_INSERT_CREDENTIAL = (
    f"INSERT INTO auth.credentials ({_CREDENTIAL_COLUMNS}) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)"
)
_LIST_CREDENTIALS = (
    f"SELECT {_CREDENTIAL_COLUMNS} FROM auth.credentials "
    "WHERE user_id = $1 AND kind = $2 ORDER BY created_at, id"
)
_LOCK_CREDENTIAL = f"SELECT {_CREDENTIAL_COLUMNS} FROM auth.credentials WHERE id = $1 FOR UPDATE"
_PASSKEY_BY_EXTERNAL_ID = f"""
    SELECT {_CREDENTIAL_COLUMNS} FROM auth.credentials
    WHERE kind = 'passkey' AND confirmed_at IS NOT NULL AND public_data->>'credential_id' = $1
"""
_LOCK_PASSKEY = f"""
    SELECT {_CREDENTIAL_COLUMNS} FROM auth.credentials
    WHERE id = $1 AND user_id = $2 AND kind = 'passkey' AND confirmed_at IS NOT NULL
    FOR UPDATE
"""
_PENDING_TOTP = f"""
    SELECT {_CREDENTIAL_COLUMNS} FROM auth.credentials
    WHERE user_id = $1 AND kind = 'totp' AND confirmed_at IS NULL
      AND public_data->>'setup_session_id' = $2
    ORDER BY created_at DESC, id DESC LIMIT 1
"""
_RESET_ACCOUNT = f"""
    SELECT {_USER_COLUMNS} FROM auth.users
    WHERE status = 'active' AND id = (
        SELECT user_id FROM auth.one_time_tokens
        WHERE purpose = 'reset_password' AND token_hash = $1 AND used_at IS NULL AND expires_at > $2
    )
"""


def _user(row: asyncpg.Record) -> UserRecord:
    return UserRecord(**dict(row))


def _session(row: asyncpg.Record) -> SessionRecord:
    return SessionRecord(**dict(row))


def _credential(row: asyncpg.Record) -> CredentialRecord:
    return CredentialRecord(**dict(row))


def _count(status: str) -> int:
    return int(status.split()[-1])


class PostgresAuthStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def _update(
        self,
        statements: dict[str, str],
        allowed: frozenset[str],
        key: UUID,
        changes: dict[str, Any],
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        check_fields(changes, allowed)
        async with self._database.unscoped_transaction(work) as connection:
            for name, value in changes.items():
                await connection.execute(statements[name], key, value)

    # Users
    async def create_user(self, user: UserRecord, *, work: UnitOfWork | None = None) -> None:
        async with self._database.unscoped_transaction(work) as connection:
            await self._insert_user(connection, user)

    @staticmethod
    async def _insert_user(connection: Connection, user: UserRecord) -> None:
        try:
            await connection.execute(
                _INSERT_USER,
                user.id,
                user.username,
                user.email,
                user.password_hash,
                user.status,
                user.created_at,
                user.is_admin,
                user.email_verified_at,
                user.approved_at,
                user.failed_logins,
                user.locked_until,
                user.mfa_enabled,
            )
        except asyncpg.UniqueViolationError as error:
            constraint = error.constraint_name or ""
            raise DuplicateUser("email" if "email" in constraint else "username") from None

    async def user_by_id(self, user_id: UUID) -> UserRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_USER_BY_ID, user_id)
        return None if row is None else _user(row)

    async def user_by_login(self, login: str) -> UserRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_USER_BY_LOGIN, login)
        return None if row is None else _user(row)

    async def update_user(self, user_id: UUID, changes: dict[str, object]) -> None:
        await self._update(_SET_USER, USER_UPDATABLE, user_id, changes)

    async def record_failed_login(
        self, user_id: UUID, lock_after: int, lock_until: datetime
    ) -> int:
        async with self._database.unscoped_transaction() as connection:
            count = await connection.fetchval(
                """
                UPDATE auth.users SET failed_logins = failed_logins + 1,
                  locked_until = CASE WHEN failed_logins + 1 >= $2 THEN $3 ELSE locked_until END
                WHERE id = $1 RETURNING failed_logins
                """,
                user_id,
                lock_after,
                lock_until,
            )
        return int(count or 0)

    async def reset_failed_logins(self, user_id: UUID) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                "UPDATE auth.users SET failed_logins = 0, locked_until = NULL WHERE id = $1",
                user_id,
            )

    async def list_users(self, limit: int = 50) -> list[UserRecord]:
        if not 1 <= limit <= 200:
            raise ValueError("User list limit must be between 1 and 200")
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(_LIST_USERS, limit)
        return [_user(row) for row in rows]

    # Sessions
    async def create_session(
        self, session: SessionRecord, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unscoped_transaction(work) as connection:
            await connection.execute(
                _INSERT_SESSION,
                session.id,
                session.user_id,
                session.token_hash,
                session.csrf_hash,
                session.created_at,
                session.last_seen_at,
                session.idle_expires_at,
                session.absolute_expires_at,
                session.step_up_at,
                session.mfa_pending,
                session.revoked_at,
                session.user_agent,
                session.client_ip,
                session.browser_binding_hash,
            )

    async def session_by_token_hash(self, token_hash: bytes) -> SessionRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_SESSION_BY_HASH, token_hash)
        return None if row is None else _session(row)

    async def update_session(self, session_id: UUID, changes: dict[str, object]) -> None:
        await self._update(_SET_SESSION, SESSION_UPDATABLE, session_id, changes)

    async def revoke_session(
        self, user_id: UUID, session_id: UUID, at: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        async with self._database.unscoped_transaction(work) as connection:
            result = await connection.execute(
                "UPDATE auth.login_sessions SET revoked_at = $3 "
                "WHERE id = $2 AND user_id = $1 AND revoked_at IS NULL",
                user_id,
                session_id,
                at,
            )
        return _count(result) == 1

    async def revoke_user_sessions(
        self, user_id: UUID, at: datetime, *, keep: UUID | None = None
    ) -> int:
        async with self._database.unscoped_transaction() as connection:
            result = await connection.execute(
                "UPDATE auth.login_sessions SET revoked_at = $2 WHERE user_id = $1 "
                "AND revoked_at IS NULL AND id IS DISTINCT FROM $3",
                user_id,
                at,
                keep,
            )
        return _count(result)

    async def list_sessions(self, user_id: UUID, now: datetime) -> list[SessionRecord]:
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(_LIST_SESSIONS, user_id, now)
        return [_session(row) for row in rows]

    # Credentials
    async def add_credential(
        self, credential: CredentialRecord, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unscoped_transaction(work) as connection:
            await connection.execute(
                _INSERT_CREDENTIAL,
                credential.id,
                credential.user_id,
                credential.kind,
                credential.created_at,
                credential.label,
                credential.secret,
                credential.key_version,
                credential.public_data,
                credential.confirmed_at,
                credential.last_used_at,
                credential.used_at,
            )

    async def credentials(self, user_id: UUID, kind: CredentialKind) -> list[CredentialRecord]:
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(_LIST_CREDENTIALS, user_id, kind)
        return [_credential(row) for row in rows]

    async def update_credential(
        self, credential_id: UUID, changes: dict[str, object], *, work: UnitOfWork | None = None
    ) -> None:
        await self._update(_SET_CREDENTIAL, CREDENTIAL_UPDATABLE, credential_id, changes, work=work)

    async def delete_credentials(
        self, user_id: UUID, kind: CredentialKind, *, work: UnitOfWork | None = None
    ) -> int:
        async with self._database.unscoped_transaction(work) as connection:
            result = await connection.execute(
                "DELETE FROM auth.credentials WHERE user_id = $1 AND kind = $2", user_id, kind
            )
        return _count(result)

    async def use_credential_once(
        self, user_id: UUID, credential_id: UUID, at: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        async with self._database.unscoped_transaction(work) as connection:
            result = await connection.execute(
                "UPDATE auth.credentials SET used_at = $3, last_used_at = $3 "
                "WHERE id = $2 AND user_id = $1 AND used_at IS NULL",
                user_id,
                credential_id,
                at,
            )
        return _count(result) == 1

    async def _consume_factor(
        self, work: DatabaseUnitOfWork, user_id: UUID, factor: SecondFactorUse | None, now: datetime
    ) -> bool:
        if factor is None or factor.verified.user_id != user_id:
            return False
        connection = work.connection_for(self._database, None)
        row = await connection.fetchrow(_LOCK_CREDENTIAL, factor.verified.id)
        if row is None:
            return False
        updates = factor.updates(_credential(row), now)
        if updates is None:
            return False
        if factor.verified.kind == "recovery_code":
            return await self.use_credential_once(user_id, factor.verified.id, now, work=work)
        await self.update_credential(factor.verified.id, updates, work=work)
        return True

    # One-time links
    async def create_one_time(
        self,
        token_id: UUID,
        user_id: UUID,
        purpose: OneTimePurpose,
        token_hash: bytes,
        created_at: datetime,
        expires_at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self._database.unscoped_transaction(work) as connection:
            await self._insert_one_time(
                connection, token_id, user_id, purpose, token_hash, created_at, expires_at
            )

    @staticmethod
    async def _insert_one_time(
        connection: Connection,
        token_id: UUID,
        user_id: UUID,
        purpose: OneTimePurpose,
        token_hash: bytes,
        created_at: datetime,
        expires_at: datetime,
    ) -> None:
        await connection.execute(
            "INSERT INTO auth.one_time_tokens "
            "(id, user_id, purpose, token_hash, created_at, expires_at) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            token_id,
            user_id,
            purpose,
            token_hash,
            created_at,
            expires_at,
        )

    async def consume_one_time(
        self, purpose: OneTimePurpose, token_hash: bytes, now: datetime
    ) -> UUID | None:
        async with self._database.unscoped_transaction() as connection:
            user_id = await connection.fetchval(
                "UPDATE auth.one_time_tokens SET used_at = $3 WHERE purpose = $1 "
                "AND token_hash = $2 AND used_at IS NULL AND expires_at > $3 RETURNING user_id",
                purpose,
                token_hash,
                now,
            )
        return user_id if isinstance(user_id, UUID) else None

    # Slider challenges
    async def create_challenge(self, challenge: ChallengeRecord) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                "INSERT INTO auth.slider_challenges "
                "(id, binding_hash, gap_x, created_at, expires_at) VALUES ($1, $2, $3, $4, $5)",
                challenge.id,
                challenge.binding_hash,
                challenge.gap_x,
                challenge.created_at,
                challenge.expires_at,
            )

    async def take_challenge(
        self,
        challenge_id: UUID,
        binding_hash: bytes,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ChallengeRecord | None:
        async with self._database.unscoped_transaction(work) as connection:
            row = await connection.fetchrow(
                "UPDATE auth.slider_challenges SET attempted_at = $3 "
                "WHERE id = $1 AND binding_hash = $2 AND attempted_at IS NULL AND expires_at > $3 "
                "RETURNING id, binding_hash, gap_x, created_at, expires_at",
                challenge_id,
                binding_hash,
                now,
            )
        return None if row is None else ChallengeRecord(**dict(row))

    async def replace_with_email_challenge(
        self,
        challenge_id: UUID,
        replacement: ChallengeRecord,
        *,
        quota_key: str,
        quota_window: datetime,
        quota_limit: int,
    ) -> EmailChallengeResult:
        if replacement.gap_x != 0:
            raise ValueError("Email challenges require an empty slider position")
        async with self._database.unscoped_transaction() as connection:
            outcome = await connection.fetchval(
                """
                WITH eligible AS (
                    SELECT id FROM auth.slider_challenges
                    WHERE id = $1 AND binding_hash = $2 AND gap_x > 0
                      AND attempted_at IS NULL AND expires_at > $3
                    FOR UPDATE
                ), quota AS (
                    INSERT INTO auth.rate_buckets AS bucket (key, window_start, hits)
                    SELECT $6, $7, 1 FROM eligible WHERE $8 > 0
                    ON CONFLICT (key, window_start) DO UPDATE SET hits = bucket.hits + 1
                        WHERE bucket.hits < $8
                    RETURNING hits
                ), consumed AS (
                    UPDATE auth.slider_challenges AS challenge
                    SET attempted_at = $3, passed = false, verdict = 'email_fallback'
                    FROM eligible
                    WHERE challenge.id = eligible.id AND EXISTS (SELECT 1 FROM quota)
                    RETURNING challenge.binding_hash
                ), created AS (
                    INSERT INTO auth.slider_challenges
                        (id, binding_hash, gap_x, created_at, expires_at)
                    SELECT $4, binding_hash, 0, $3, $5 FROM consumed
                    RETURNING id
                )
                SELECT CASE
                    WHEN EXISTS (SELECT 1 FROM created) THEN 'replaced'
                    WHEN EXISTS (SELECT 1 FROM eligible) THEN 'rate_limited'
                    ELSE 'unavailable'
                END
                """,
                challenge_id,
                replacement.binding_hash,
                replacement.created_at,
                replacement.id,
                replacement.expires_at,
                quota_key,
                quota_window,
                quota_limit,
            )
        return cast(EmailChallengeResult, outcome)

    async def finish_challenge(
        self, challenge_id: UUID, passed: bool, verdict: str, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unscoped_transaction(work) as connection:
            await connection.execute(
                "UPDATE auth.slider_challenges SET passed = $2, verdict = $3 WHERE id = $1",
                challenge_id,
                passed,
                verdict,
            )

    # Throttling
    async def hit(self, key: str, window_start: datetime, *, work: UnitOfWork | None = None) -> int:
        async with self._database.unscoped_transaction(work) as connection:
            hits = await connection.fetchval(
                "INSERT INTO auth.rate_buckets (key, window_start, hits) VALUES ($1, $2, 1) "
                "ON CONFLICT (key, window_start) DO UPDATE SET hits = auth.rate_buckets.hits + 1 "
                "RETURNING hits",
                key,
                window_start,
            )
        return int(hits)

    async def purge_expired(self, now: datetime) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                "DELETE FROM auth.slider_challenges WHERE expires_at < $1", now
            )
            await connection.execute(
                "DELETE FROM auth.passkey_challenges WHERE expires_at <= $1", now
            )
            await connection.execute(
                "DELETE FROM auth.rate_buckets WHERE window_start < $1", now - timedelta(days=1)
            )


class PostgresRegistrationStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._users = PostgresAuthStore(database)
        self._admin = PostgresInstanceAdmin(database)
        self._events = events

    async def register(
        self, draft: RegistrationDraft, *, work: UnitOfWork | None = None
    ) -> UserRecord:
        if work is None:
            async with self._database.unscoped_unit_of_work() as unit:
                return await self._register(draft, unit)
        if not isinstance(work, DatabaseUnitOfWork):
            raise InvalidUnitOfWork("Registration requires an unscoped PostgreSQL unit of work")
        # The caller may catch a domain error and continue its transaction.
        async with work.connection_for(self._database, None).transaction():
            return await self._register(draft, work)

    async def _register(self, draft: RegistrationDraft, work: DatabaseUnitOfWork) -> UserRecord:
        # The claim locks the settings row so the policy and bootstrap decision agree.
        is_admin = await self._admin.claim_first_admin(draft.user_id, work=work)
        policy = await self._admin.registration_policy(work=work)
        if not is_admin:
            if policy.registration_mode == "closed":
                raise RegistrationForbidden
            if policy.registration_mode == "invite" and (
                draft.invitation_hash is None
                or not await self._admin.consume_invite(
                    draft.invitation_hash, draft.user_id, work=work
                )
            ):
                raise RegistrationForbidden
        user = draft.account(is_admin=is_admin, mode=policy.registration_mode)
        await self._users.create_user(user, work=work)
        if user.status == "pending_verification" and draft.verification_hash is not None:
            await self._users.create_one_time(
                user.id,
                user.id,
                "verify_email",
                draft.verification_hash,
                draft.now,
                draft.verification_expires_at,
                work=work,
            )
        await self._events._append_account_event(work, user.id, "user.registered")
        return user

    async def verify_registration_email(self, token_hash: bytes, now: datetime) -> bool:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            token = await connection.fetchrow(
                """
                SELECT id, user_id FROM auth.one_time_tokens
                WHERE purpose = 'verify_email' AND token_hash = $1 AND used_at IS NULL AND expires_at > $2
                FOR UPDATE
                """,
                token_hash,
                now,
            )
            if token is None:
                return False
            user_id = await connection.fetchval(
                """
                UPDATE auth.users SET status = 'active', email_verified_at = $2, updated_at = $2
                WHERE id = $1 AND status = 'pending_verification' RETURNING id
                """,
                token["user_id"],
                now,
            )
            if user_id is None:
                return False
            await connection.execute(
                "UPDATE auth.one_time_tokens SET used_at = $2 WHERE id = $1", token["id"], now
            )
            await self._events._append_account_event(work, user_id, "user.verified")
            return True


class PostgresLoginStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._auth = PostgresAuthStore(database)
        self._events = events

    async def user_by_login(self, login: str) -> UserRecord | None:
        return await self._auth.user_by_login(login)

    async def login_failures(self, window: LoginWindow, now: datetime) -> LoginThrottle:
        async with self._database.unscoped_transaction() as connection:
            return await self._login_throttle(connection, window, now)

    @staticmethod
    async def _login_throttle(
        connection: Connection, window: LoginWindow, now: datetime
    ) -> LoginThrottle:
        row = await connection.fetchrow(
            """
            SELECT
                COALESCE((SELECT hits FROM auth.rate_buckets WHERE key = $2 AND window_start = $1),
                         0) AS ip_failures,
                COALESCE((SELECT hits FROM auth.rate_buckets WHERE key = $3 AND window_start = $1),
                         0) AS identifier_failures,
                (SELECT max(window_start) FROM auth.rate_buckets
                 WHERE key = $4 AND window_start > $5) AS locked_since
            """,
            window.started_at,
            window.ip_key,
            window.identifier_key,
            window.identifier_lock_key,
            now - LOGIN_WINDOW,
        )
        assert row is not None
        locked_since = row["locked_since"]
        return LoginThrottle(
            row["ip_failures"],
            row["identifier_failures"],
            locked_since + LOGIN_WINDOW if locked_since is not None else None,
        )

    @staticmethod
    async def _counts(connection: Connection, start: datetime, *keys: str) -> dict[str, int]:
        rows = await connection.fetch(
            "SELECT key, hits FROM auth.rate_buckets WHERE window_start = $1 AND key = ANY($2::text[])",
            start,
            list(keys),
        )
        return {row["key"]: row["hits"] for row in rows}

    @staticmethod
    async def _current_account(connection: Connection, expected: UserRecord) -> UserRecord | None:
        row = await connection.fetchrow(_LOCK_USER, expected.id)
        if row is None:
            return None
        current = _user(row)
        if not compare_digest(current.password_hash.encode(), expected.password_hash.encode()):
            return None
        return current

    async def fail_login(
        self,
        window: LoginWindow,
        user: UserRecord | None,
        now: datetime,
        *,
        ip: ClientAddress,
        user_agent: str | None,
    ) -> LoginFailure:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            account = await self._current_account(connection, user) if user is not None else None
            # Serialise failures for an identifier that may not have an account row to lock.
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 7526))",
                window.identifier_lock_key,
            )
            throttle = await self._login_throttle(connection, window, now)
            if (locked_until := throttle.locked_until(account, now)) is not None:
                return LoginFailure(throttle.ip_failures, locked_until=locked_until)

            ip_count = await self._auth.hit(window.ip_key, window.started_at, work=work)
            identifier_count = await self._auth.hit(
                window.identifier_key, window.started_at, work=work
            )
            if (
                account is None or account.status != "active"
            ) and identifier_count >= LOGIN_LOCK_AFTER:
                await self._auth.hit(window.identifier_lock_key, now, work=work)
            if account is None or account.status == "deleted":
                return LoginFailure(ip_count)

            metadata = login_audit(ip, user_agent)
            await self._events._append_account_event(work, account.id, "login.failed", metadata)
            if account.status != "active":
                return LoginFailure(ip_count)

            count = await self._auth.hit(
                window.account_key(account.id), window.started_at, work=work
            )
            newly_locked = count >= LOGIN_LOCK_AFTER
            until = now + LOGIN_WINDOW if newly_locked else account.locked_until
            await connection.execute(
                "UPDATE auth.users SET failed_logins = $2, locked_until = $3, updated_at = $4 "
                "WHERE id = $1",
                account.id,
                count,
                until,
                now,
            )
            if newly_locked:
                await self._events._append_account_event(
                    work, account.id, "account.locked", metadata
                )
            return LoginFailure(ip_count, newly_locked)

    async def finish_login(
        self,
        window: LoginWindow,
        user: UserRecord,
        session: SessionRecord,
        *,
        challenge_passed: bool,
        replacement_hash: str | None,
        previous_token_hash: bytes | None,
    ) -> LoginCommit:
        now = session.created_at
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            account = await self._current_account(connection, user)
            if (
                account is None
                or account.status != "active"
                or account.mfa_enabled != user.mfa_enabled
                or session.user_id != account.id
            ):
                return LoginCommit("stale")
            if account.locked_until is not None and account.locked_until > now:
                return LoginCommit("locked", locked_until=account.locked_until)
            account_key = window.account_key(account.id)
            counts = await self._counts(
                connection, window.started_at, window.ip_key, window.identifier_key, account_key
            )
            if counts.get(window.ip_key, 0) >= LOGIN_IP_LIMIT:
                return LoginCommit("rate_limited")
            if (
                not challenge_passed
                and max(counts.get(account_key, 0), counts.get(window.identifier_key, 0))
                >= LOGIN_SLIDER_AFTER
            ):
                return LoginCommit("slider_required")

            await connection.execute(
                "UPDATE auth.users SET password_hash = coalesce($2, password_hash), "
                "failed_logins = 0, locked_until = NULL, updated_at = $3 WHERE id = $1",
                account.id,
                replacement_hash,
                now,
            )
            await connection.execute(
                "DELETE FROM auth.rate_buckets WHERE window_start = $1 AND key IN ($2, $3)",
                window.started_at,
                window.identifier_key,
                account_key,
            )
            new_browser = await self._persist_login(work, session, previous_token_hash)
            return LoginCommit("created", new_browser=new_browser)

    async def _persist_login(
        self, work: DatabaseUnitOfWork, session: SessionRecord, previous_token_hash: bytes | None
    ) -> bool:
        """Issue an authenticated session while its account is locked."""
        connection = work.connection_for(self._database, None)
        user_id = session.user_id
        known_browser = await connection.fetchval(
            "SELECT EXISTS (SELECT FROM auth.login_sessions "
            "WHERE user_id = $1 AND browser_binding_hash = $2)",
            user_id,
            session.browser_binding_hash,
        )
        if previous_token_hash is not None:
            retired = await connection.fetchval(
                "UPDATE auth.login_sessions SET revoked_at = $3 "
                "WHERE user_id = $1 AND token_hash = $2 AND revoked_at IS NULL RETURNING id",
                user_id,
                previous_token_hash,
                session.created_at,
            )
            if retired is not None:
                await self._events._append_account_event(
                    work, user_id, "session.revoked", {"session_id": str(retired)}
                )
        await self._auth.create_session(session, work=work)
        metadata = login_audit(session.client_ip, session.user_agent)
        metadata["new_browser"] = not known_browser
        await self._events._append_account_event(work, user_id, "login.succeeded", metadata)
        await self._events._append_account_event(
            work, user_id, "session.created", {"session_id": str(session.id)}
        )
        return not known_browser

    async def active_session(self, token_hash: bytes, now: datetime) -> SessionIdentity | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(
                """
                SELECT s.*, u.is_admin, u.mfa_enabled
                FROM auth.login_sessions AS s JOIN auth.users AS u ON u.id = s.user_id
                WHERE s.token_hash = $1 AND s.revoked_at IS NULL
                  AND s.idle_expires_at > $2 AND s.absolute_expires_at > $2 AND u.status = 'active'
                """,
                token_hash,
                now,
            )
        if row is None:
            return None
        fields = dict(row)
        is_admin = fields.pop("is_admin")
        mfa_enabled = fields.pop("mfa_enabled")
        return SessionIdentity(SessionRecord(**fields), is_admin, mfa_enabled)

    async def touch_session(self, session_id: UUID, now: datetime) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                """
                UPDATE auth.login_sessions AS s SET last_seen_at = $2,
                  idle_expires_at = least(absolute_expires_at, $3)
                FROM auth.users AS u
                WHERE s.id = $1 AND s.revoked_at IS NULL AND NOT s.mfa_pending
                  AND s.idle_expires_at > $2 AND s.absolute_expires_at > $2 AND s.last_seen_at < $4
                  AND u.id = s.user_id AND u.status = 'active'
                """,
                session_id,
                now,
                now + SESSION_IDLE,
                now - SESSION_TOUCH_INTERVAL,
            )


class PostgresAccountStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._auth = PostgresAuthStore(database)
        self._events = events

    async def profile(self, user_id: UUID) -> AccountProfile | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_PROFILE, user_id)
        return AccountProfile(**dict(row)) if row is not None else None

    async def update_profile(
        self, user_id: UUID, changes: ProfileChanges, now: datetime
    ) -> AccountProfile | None:
        if not changes:
            return await self.profile(user_id)
        async with self._database.unscoped_transaction() as connection:
            zone = changes.get("time_zone")
            if zone is not None and not await connection.fetchval(
                "SELECT EXISTS (SELECT FROM pg_catalog.pg_timezone_names WHERE name = $1)", zone
            ):
                raise UnknownTimeZone("Unknown time zone")
            row = await connection.fetchrow(
                _UPDATE_PROFILE,
                user_id,
                "locale" in changes,
                changes.get("locale"),
                "time_zone" in changes,
                zone,
                now,
            )
        return AccountProfile(**dict(row)) if row is not None else None

    async def list_sessions(self, user_id: UUID, now: datetime) -> list[SessionRecord]:
        return await self._auth.list_sessions(user_id, now)

    async def revoke_session(self, user_id: UUID, session_id: UUID, now: datetime) -> bool:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            retired = await connection.fetchval(
                """
                UPDATE auth.login_sessions SET revoked_at = $3
                WHERE user_id = $1 AND id = $2 AND revoked_at IS NULL
                  AND idle_expires_at > $3 AND absolute_expires_at > $3
                RETURNING id
                """,
                user_id,
                session_id,
                now,
            )
            if retired is None:
                return False
            await self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(retired)}
            )
            return True

    async def revoke_all_sessions(
        self, user_id: UUID, now: datetime, *, keep: UUID | None = None
    ) -> int:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            # Serialize with session issuance for this account.
            await connection.fetchval("SELECT id FROM auth.users WHERE id = $1 FOR UPDATE", user_id)
            return await self._revoke_live_sessions(work, user_id, now, keep=keep)

    async def _revoke_live_sessions(
        self, work: DatabaseUnitOfWork, user_id: UUID, now: datetime, *, keep: UUID | None
    ) -> int:
        connection = work.connection_for(self._database, None)
        rows = await connection.fetch(
            """
            UPDATE auth.login_sessions SET revoked_at = $2
            WHERE user_id = $1 AND id IS DISTINCT FROM $3 AND revoked_at IS NULL
              AND idle_expires_at > $2 AND absolute_expires_at > $2
            RETURNING id
            """,
            user_id,
            now,
            keep,
        )
        for row in rows:
            await self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(row["id"])}
            )
        return len(rows)


class PostgresAccountClosure:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    async def request(self, ctx: TenantContext, at: datetime, now: datetime) -> ClosureOutcome:
        async with self._database.unit_of_work(ctx) as work:
            connection = work.connection_for(self._database, ctx)
            row = await connection.fetchrow(
                """
                SELECT u.is_admin AND NOT EXISTS (
                         SELECT FROM auth.users AS o WHERE o.id <> u.id AND o.is_admin
                           AND o.status = 'active' AND o.delete_after IS NULL) AS last_admin,
                       EXISTS (
                         SELECT FROM public.group_members AS m
                         WHERE m.user_id = u.id AND m.role = 'owner'
                           AND EXISTS (SELECT FROM public.group_members AS o
                                       WHERE o.group_id = m.group_id AND o.user_id <> u.id)
                           AND NOT EXISTS (SELECT FROM public.group_members AS o
                                           WHERE o.group_id = m.group_id AND o.user_id <> u.id
                                             AND o.role = 'owner')) AS group_owner
                FROM auth.users AS u WHERE u.id = $1 AND u.status = 'active' FOR UPDATE OF u
                """,
                ctx.user_id,
            )
            if row is None:
                return "unavailable"
            if row["last_admin"]:
                return "last_admin"
            if row["group_owner"]:
                return "group_owner"
            await connection.execute(
                "UPDATE auth.users SET delete_after = $2, updated_at = $3 WHERE id = $1",
                ctx.user_id,
                at,
                now,
            )
            await self._events.append(
                ctx, account_event(ctx.user_id, "user.deletion_requested"), uow=work
            )
            return "scheduled"

    async def cancel(self, ctx: TenantContext, now: datetime) -> bool:
        async with self._database.unit_of_work(ctx) as work:
            connection = work.connection_for(self._database, ctx)
            changed = await connection.fetchval(
                """
                UPDATE auth.users SET delete_after = NULL, updated_at = $2
                WHERE id = $1 AND status = 'active' AND delete_after IS NOT NULL RETURNING id
                """,
                ctx.user_id,
                now,
            )
            if changed is None:
                return False
            await self._events.append(
                ctx, account_event(ctx.user_id, "user.deletion_cancelled"), uow=work
            )
            return True

    async def due(self, now: datetime) -> list[UUID]:
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(
                "SELECT id FROM auth.users WHERE delete_after <= $1 ORDER BY delete_after LIMIT 20",
                now,
            )
        return [row["id"] for row in rows]

    async def close(self, user_id: UUID, now: datetime) -> list[str]:
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(
                "SELECT sha256 FROM public.mantle_close_account($1, $2)", user_id, now
            )
        return [row["sha256"] for row in rows]

    async def purge(self, user_id: UUID, now: datetime) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                "SELECT public.mantle_purge_account($1, $2)", user_id, now, timeout=900
            )


class PostgresRecoveryStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._auth = PostgresAuthStore(database)
        self._sessions = PostgresAccountStore(database, events)
        self._events = events

    @staticmethod
    async def _lock_account(connection: Connection, user_id: UUID) -> UserRecord | None:
        row = await connection.fetchrow(_LOCK_USER, user_id)
        return _user(row) if row is not None else None

    @staticmethod
    async def _step_up(
        connection: Connection, user_id: UUID, session_id: UUID, now: datetime
    ) -> RecoveryStatus:
        row = await connection.fetchrow(
            """
            SELECT step_up_at FROM auth.login_sessions
            WHERE id = $1 AND user_id = $2 AND revoked_at IS NULL AND NOT mfa_pending
              AND idle_expires_at > $3 AND absolute_expires_at > $3
            FOR UPDATE
            """,
            session_id,
            user_id,
            now,
        )
        if row is None:
            return "unauthenticated"
        return "done" if recent_step_up(row["step_up_at"], now) else "step_up_required"

    @staticmethod
    async def _lock_link(
        connection: Connection,
        user_id: UUID,
        purpose: Literal["reset_password", "change_email"],
        token_hash: bytes,
        now: datetime,
    ) -> asyncpg.Record | None:
        return await connection.fetchrow(
            """
            SELECT id, email_target FROM auth.one_time_tokens
            WHERE user_id = $1 AND purpose = $2 AND token_hash = $3 AND used_at IS NULL
              AND expires_at > $4 FOR UPDATE
            """,
            user_id,
            purpose,
            token_hash,
            now,
        )

    async def issue_reset(self, user: UserRecord, link: RecoveryLink) -> bool:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            account = await self._lock_account(connection, user.id)
            if not same_account_credentials(account, user):
                return False
            await self._auth.create_one_time(
                link.id,
                user.id,
                "reset_password",
                link.token_hash,
                link.issued_at,
                link.expires_at,
                work=work,
            )
            return True

    async def reset_account(self, token_hash: bytes, now: datetime) -> UserRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_RESET_ACCOUNT, token_hash, now)
        return _user(row) if row is not None else None

    async def reset_password(
        self,
        user: UserRecord,
        token_hash: bytes,
        password_hash: str,
        now: datetime,
        *,
        factor: SecondFactorUse | None,
    ) -> RecoveryStatus:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            account = await self._lock_account(connection, user.id)
            if account is None or not same_account_credentials(account, user):
                return "not_found"
            if (
                await self._lock_link(connection, user.id, "reset_password", token_hash, now)
                is None
            ):
                return "not_found"
            if account.mfa_enabled and not await self._auth._consume_factor(
                work, user.id, factor, now
            ):
                return "mfa_required"
            await self._save_password(work, user.id, password_hash, now, keep=None)
            await self._events._append_account_event(work, user.id, "password.reset")
            return "done"

    async def change_password(
        self, user: UserRecord, session_id: UUID, password_hash: str, now: datetime
    ) -> RecoveryStatus:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            account = await self._lock_account(connection, user.id)
            if not same_account_credentials(account, user):
                return "unauthenticated"
            step = await self._step_up(connection, user.id, session_id, now)
            if step != "done":
                return step
            await self._save_password(work, user.id, password_hash, now, keep=session_id)
            await self._events._append_account_event(work, user.id, "password.changed")
            return "done"

    async def _save_password(
        self,
        work: DatabaseUnitOfWork,
        user_id: UUID,
        password_hash: str,
        now: datetime,
        *,
        keep: UUID | None,
    ) -> None:
        connection = work.connection_for(self._database, None)
        await connection.execute(
            "UPDATE auth.users SET password_hash = $2, failed_logins = 0, locked_until = NULL, "
            "updated_at = $3 WHERE id = $1",
            user_id,
            password_hash,
            now,
        )
        await self._invalidate_links(connection, user_id, now)
        await self._sessions._revoke_live_sessions(work, user_id, now, keep=keep)

    @staticmethod
    async def _invalidate_links(connection: Connection, user_id: UUID, now: datetime) -> None:
        await connection.execute(
            "UPDATE auth.one_time_tokens SET used_at = $2 WHERE user_id = $1 "
            "AND purpose IN ('reset_password', 'change_email') AND used_at IS NULL",
            user_id,
            now,
        )

    async def begin_email_change(
        self, user_id: UUID, session_id: UUID, email: str, link: RecoveryLink
    ) -> RecoveryStatus:
        async with self._database.unscoped_transaction() as connection:
            account = await self._lock_account(connection, user_id)
            if account is None or account.status != "active":
                return "unauthenticated"
            step = await self._step_up(connection, user_id, session_id, link.issued_at)
            if step != "done":
                return step
            if await connection.fetchval(
                "SELECT EXISTS (SELECT FROM auth.users WHERE email = $1::text::public.citext)",
                email,
            ):
                raise DuplicateUser("email")
            await connection.execute(
                "UPDATE auth.one_time_tokens SET used_at = $2 "
                "WHERE user_id = $1 AND purpose = 'change_email' AND used_at IS NULL",
                user_id,
                link.issued_at,
            )
            await connection.execute(
                "INSERT INTO auth.one_time_tokens "
                "(id, user_id, purpose, token_hash, created_at, expires_at, email_target) "
                "VALUES ($1, $2, 'change_email', $3, $4, $5, $6)",
                link.id,
                user_id,
                link.token_hash,
                link.issued_at,
                link.expires_at,
                email,
            )
            return "done"

    async def confirm_email_change(self, token_hash: bytes, now: datetime) -> bool:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            user_id = await connection.fetchval(
                "SELECT user_id FROM auth.one_time_tokens WHERE purpose = 'change_email' "
                "AND token_hash = $1 AND used_at IS NULL AND expires_at > $2",
                token_hash,
                now,
            )
            if user_id is None:
                return False
            account = await self._lock_account(connection, user_id)
            if account is None or account.status != "active":
                return False
            link = await self._lock_link(connection, user_id, "change_email", token_hash, now)
            if link is None:
                return False
            try:
                await connection.execute(
                    "UPDATE auth.users SET email = $2, email_verified_at = $3, updated_at = $3 "
                    "WHERE id = $1",
                    user_id,
                    link["email_target"],
                    now,
                )
            except asyncpg.UniqueViolationError:
                raise DuplicateUser("email") from None
            await self._invalidate_links(connection, user_id, now)
            await self._events._append_account_event(work, user_id, "email.changed")
            return True


class PostgresMfaStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._auth = PostgresAuthStore(database)
        self._accounts = PostgresAccountStore(database, events)
        self._logins = PostgresLoginStore(database, events)
        self._admin = PostgresInstanceAdmin(database)
        self._events = events

    @staticmethod
    async def _lock_session(
        connection: Connection,
        user_id: UUID,
        session_id: UUID,
        now: datetime,
        *,
        pending: bool = False,
        recent: bool = False,
    ) -> tuple[UserRecord, SessionRecord] | MfaResult:
        account = await connection.fetchrow(_LOCK_USER, user_id)
        if account is None or account["status"] != "active":
            return "unauthenticated"
        row = await connection.fetchrow(_LOCK_SESSION, session_id, user_id)
        if row is None:
            return "unauthenticated"
        session = _session(row)
        if not session.active_at(now) or session.mfa_pending != pending:
            return "unauthenticated"
        if recent and not recent_step_up(session.step_up_at, now):
            return "step_up_required"
        return _user(account), session

    async def begin_totp(
        self, session_id: UUID, pending: CredentialRecord, now: datetime
    ) -> MfaResult:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(
                connection, pending.user_id, session_id, now, recent=True
            )
            if isinstance(context, str):
                return context
            if await self._has_factor(connection, pending.user_id, "totp"):
                return "already_exists"
            await connection.execute(
                "DELETE FROM auth.credentials WHERE user_id = $1 AND kind = 'totp' AND confirmed_at IS NULL",
                pending.user_id,
            )
            await self._auth.add_credential(pending, work=work)
            return "done"

    async def pending_totp(
        self, user_id: UUID, session_id: UUID, now: datetime
    ) -> CredentialRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_PENDING_TOTP, user_id, str(session_id))
        if row is None:
            return None
        pending = _credential(row)
        return pending if valid_totp_setup(pending, session_id, now) else None

    @staticmethod
    async def _has_factor(
        connection: Connection, user_id: UUID, kind: CredentialKind, *, exclude: UUID | None = None
    ) -> bool:
        return bool(
            await connection.fetchval(
                "SELECT EXISTS (SELECT FROM auth.credentials "
                "WHERE user_id = $1 AND kind = $2 AND confirmed_at IS NOT NULL "
                "AND ($3::uuid IS NULL OR id <> $3))",
                user_id,
                kind,
                exclude,
            )
        )

    async def confirm_totp(
        self,
        previous_id: UUID,
        replacement: SessionRecord,
        pending: CredentialRecord,
        step: int,
        recovery_codes: tuple[CredentialRecord, ...],
    ) -> MfaResult:
        now = replacement.created_at
        user_id = replacement.user_id
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context
            row = await connection.fetchrow(_LOCK_CREDENTIAL, pending.id)
            if (
                row is None
                or row["user_id"] != user_id
                or not same_totp_setup(_credential(row), pending, previous_id, now, step)
            ):
                return "not_found"
            await self._auth.update_credential(
                pending.id,
                {"confirmed_at": now, "last_used_at": now, "public_data": {"last_step": step}},
                work=work,
            )
            await self._set_mfa_enabled(connection, user_id, now, enabled=True)
            await self._events._append_account_event(
                work, user_id, "credential.added", {"credential_id": str(pending.id)}
            )
            await self._replace_codes(work, user_id, recovery_codes)
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done"

    async def disable_totp(self, previous_id: UUID, replacement: SessionRecord) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            if not await self._has_factor(connection, user_id, "totp"):
                return "not_found"
            has_passkey = await self._has_factor(connection, user_id, "passkey")
            policy = await self._admin.registration_policy(work=work)
            if not has_passkey and requires_mfa(policy.mfa_required, is_admin=account.is_admin):
                return "required"
            deleted = await connection.fetch(
                "DELETE FROM auth.credentials WHERE user_id = $1 AND kind = 'totp' RETURNING id, confirmed_at",
                user_id,
            )
            for row in deleted:
                if row["confirmed_at"] is not None:
                    await self._events._append_account_event(
                        work, user_id, "credential.removed", {"credential_id": str(row["id"])}
                    )
            if not has_passkey:
                await self._replace_codes(work, user_id, ())
            await self._set_mfa_enabled(connection, user_id, now, enabled=has_passkey)
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done"

    async def _replace_codes(
        self, work: DatabaseUnitOfWork, user_id: UUID, codes: tuple[CredentialRecord, ...]
    ) -> None:
        removed = await self._auth.delete_credentials(user_id, "recovery_code", work=work)
        if removed:
            await self._events._append_account_event(work, user_id, "credential.removed")
        for credential in codes:
            await self._auth.add_credential(credential, work=work)
        if codes:
            await self._events._append_account_event(work, user_id, "credential.added")

    async def regenerate_recovery_codes(
        self,
        user_id: UUID,
        session_id: UUID,
        recovery_codes: tuple[CredentialRecord, ...],
        now: datetime,
    ) -> MfaResult:
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, session_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            if not account.mfa_enabled or not (
                await self._has_factor(connection, user_id, "totp")
                or await self._has_factor(connection, user_id, "passkey")
            ):
                return "mfa_required"
            await self._replace_codes(work, user_id, recovery_codes)
            return "done"

    async def complete_mfa(
        self, previous_id: UUID, replacement: SessionRecord, factor: SecondFactorUse
    ) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, previous_id, now, pending=True)
            if isinstance(context, str):
                return context
            account, _ = context
            if not account.mfa_enabled or not await self._auth._consume_factor(
                work, user_id, factor, now
            ):
                return "unauthenticated"
            await self._rotate(work, previous_id, replacement, all_sessions=False)
            return "done"

    async def step_up(
        self, previous_id: UUID, replacement: SessionRecord, proof: StepUpProof
    ) -> bool:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, previous_id, now)
            if isinstance(context, str):
                return False
            account, _ = context
            if isinstance(proof, UserRecord):
                verified = same_account_credentials(account, proof)
            else:
                verified = account.mfa_enabled and await self._auth._consume_factor(
                    work, user_id, proof, now
                )
            if not verified:
                return False
            await self._rotate(work, previous_id, replacement, all_sessions=False)
            return True

    async def issue_passkey_challenge(self, challenge: PasskeyChallenge, now: datetime) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                "DELETE FROM auth.passkey_challenges WHERE expires_at <= $1", now
            )
            await connection.execute(
                "INSERT INTO auth.passkey_challenges "
                "(id, purpose, challenge_hash, binding_hash, expires_at) VALUES ($1, $2, $3, $4, $5)",
                challenge.id,
                challenge.purpose,
                challenge.challenge_hash,
                challenge.binding_hash,
                challenge.expires_at,
            )

    async def take_passkey_challenge(
        self, challenge_id: UUID, purpose: PasskeyPurpose, binding: bytes, now: datetime
    ) -> bytes | None:
        async with self._database.unscoped_transaction() as connection:
            result: bytes | None = await connection.fetchval(
                "DELETE FROM auth.passkey_challenges WHERE id = $1 AND purpose = $2 "
                "AND binding_hash = $3 AND expires_at > $4 RETURNING challenge_hash",
                challenge_id,
                purpose,
                binding,
                now,
            )
        return result

    async def passkey_by_external_id(self, external_id: str) -> CredentialRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_PASSKEY_BY_EXTERNAL_ID, external_id)
        return _credential(row) if row is not None else None

    async def add_passkey(
        self,
        previous_id: UUID,
        replacement: SessionRecord,
        credential: CredentialRecord,
        recovery_codes: tuple[CredentialRecord, ...],
    ) -> tuple[MfaResult, bool]:
        user_id, now = replacement.user_id, replacement.created_at
        if (
            credential.user_id != user_id
            or credential.kind != "passkey"
            or credential.confirmed_at is None
            or not isinstance(credential.public_data.get("credential_id"), str)
        ):
            return "unauthenticated", False
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context, False
            account, _ = context
            try:
                async with connection.transaction():
                    await self._auth.add_credential(credential, work=work)
            except asyncpg.UniqueViolationError as exc:
                if exc.constraint_name != "credentials_passkey_id_idx":
                    raise
                return "already_exists", False
            await self._events._append_account_event(
                work, user_id, "credential.added", {"credential_id": str(credential.id)}
            )
            first_factor = not account.mfa_enabled
            if first_factor:
                await self._set_mfa_enabled(connection, user_id, now, enabled=True)
                await self._replace_codes(work, user_id, recovery_codes)
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done", first_factor

    async def remove_passkey(
        self, previous_id: UUID, replacement: SessionRecord, credential_id: UUID
    ) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            context = await self._lock_session(connection, user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            row = await connection.fetchrow(_LOCK_PASSKEY, credential_id, user_id)
            if row is None:
                return "not_found"
            has_factor = await self._has_factor(
                connection, user_id, "passkey", exclude=credential_id
            ) or await self._has_factor(connection, user_id, "totp")
            if not has_factor:
                policy = await self._admin.registration_policy(work=work)
                if requires_mfa(policy.mfa_required, is_admin=account.is_admin):
                    return "required"
                await self._replace_codes(work, user_id, ())
                await self._set_mfa_enabled(connection, user_id, now, enabled=False)
            await connection.execute("DELETE FROM auth.credentials WHERE id = $1", credential_id)
            await self._events._append_account_event(
                work, user_id, "credential.removed", {"credential_id": str(credential_id)}
            )
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done"

    @staticmethod
    async def _set_mfa_enabled(
        connection: Connection, user_id: UUID, now: datetime, *, enabled: bool
    ) -> None:
        await connection.execute(
            "UPDATE auth.users SET mfa_enabled = $2, updated_at = $3 WHERE id = $1",
            user_id,
            enabled,
            now,
        )

    async def finish_passkey_login(
        self, assertion: PasskeyAssertion, session: SessionRecord, previous_token_hash: bytes | None
    ) -> PasskeyLoginCommit:
        user_id, now = session.user_id, session.created_at
        async with self._database.unscoped_unit_of_work() as work:
            connection = work.connection_for(self._database, None)
            account = await connection.fetchrow(_LOCK_USER, user_id)
            if (
                account is None
                or account["status"] != "active"
                or not account["mfa_enabled"]
                or (account["locked_until"] is not None and account["locked_until"] > now)
            ):
                return PasskeyLoginCommit("rejected")
            row = await connection.fetchrow(_LOCK_PASSKEY, assertion.credential.id, user_id)
            if row is None:
                return PasskeyLoginCommit("rejected")
            current = _credential(row)
            previous = assertion.previous_counter(current)
            if previous is None:
                return PasskeyLoginCommit("rejected")
            if assertion.counter_rejected(previous):
                await self._events._append_account_event(
                    work, user_id, "credential.counter_rejected", {"credential_id": str(current.id)}
                )
                return PasskeyLoginCommit("counter_rejected", account["email"])
            await self._auth.update_credential(
                current.id,
                {
                    "public_data": {**current.public_data, "sign_count": assertion.sign_count},
                    "last_used_at": now,
                },
                work=work,
            )
            new_browser = await self._logins._persist_login(work, session, previous_token_hash)
            return PasskeyLoginCommit("created", account["email"] if new_browser else None)

    async def _rotate(
        self,
        work: DatabaseUnitOfWork,
        previous_id: UUID,
        replacement: SessionRecord,
        *,
        all_sessions: bool,
    ) -> None:
        user_id, now = replacement.user_id, replacement.created_at
        if all_sessions:
            await self._accounts._revoke_live_sessions(work, user_id, now, keep=None)
        else:
            await self._auth.revoke_session(user_id, previous_id, now, work=work)
            await self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(previous_id)}
            )
        await self._auth.create_session(replacement, work=work)
        await self._events._append_account_event(
            work, user_id, "session.created", {"session_id": str(replacement.id)}
        )


@asynccontextmanager
async def _tenant_work(
    database: Database, tenant: TenantContext, work: UnitOfWork | None
) -> AsyncIterator[DatabaseUnitOfWork]:
    if work is None:
        async with database.unit_of_work(tenant) as owned:
            yield owned
    elif isinstance(work, DatabaseUnitOfWork):
        work.connection_for(database, tenant)
        yield work
    else:
        raise InvalidUnitOfWork("A PostgreSQL tenant unit of work is required")


class PostgresTokenStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    async def resolve_token_prefix(self, prefix: str) -> TokenLookup | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow("SELECT * FROM public.mantle_resolve_token($1)", prefix)
        return TokenLookup(**dict(row)) if row is not None else None

    @staticmethod
    async def _grants(
        connection: Connection, owner: UUID, tokens: list[UUID]
    ) -> dict[UUID, list[Grant]]:
        rows = await connection.fetch(
            """
            SELECT token_id, scope_pattern, ops, confirm FROM public.token_grants
            WHERE owner_kind = 'user' AND owner_id = $1 AND token_id = ANY($2::uuid[])
            ORDER BY token_id, id
            """,
            owner,
            tokens,
        )
        grouped: dict[UUID, list[Grant]] = {}
        for row in rows:
            grouped.setdefault(row["token_id"], []).append(
                Grant(row["scope_pattern"], tuple(row["ops"]), row["confirm"])
            )
        return grouped

    @tenant_query
    async def authorize_token(
        self, tenant: TenantContext, token_id: UUID, now: datetime
    ) -> TokenAuthorization | None:
        async with self._database.tenant_transaction(tenant) as connection:
            row = await connection.fetchrow(
                """
                SELECT t.last_used_at FROM public.access_tokens AS t
                JOIN auth.users AS u ON u.id = t.owner_id AND u.status = 'active'
                CROSS JOIN admin.registration_policy() AS p
                WHERE t.owner_kind = 'user' AND t.owner_id = $1 AND t.id = $2
                  AND t.kind = 'personal' AND t.revoked_at IS NULL AND t.expires_at > $3
                  AND (u.mfa_enabled OR (p.mfa_required <> 'all'
                       AND (NOT u.is_admin OR p.mfa_required <> 'admins')))
                """,
                tenant.user_id,
                token_id,
                now,
            )
            if row is None:
                return None
            grants = await self._grants(connection, tenant.user_id, [token_id])
        return TokenAuthorization(tuple(grants.get(token_id, ())), row["last_used_at"])

    @tenant_query
    async def list_tokens(
        self, tenant: TenantContext, *, before: UUID | None, limit: int
    ) -> list[TokenListing]:
        validate_scope_limit(limit)
        async with self._database.tenant_transaction(tenant) as connection:
            rows = await connection.fetch(
                """
                SELECT id, name, prefix, created_at, expires_at, last_used_at, revoked_at
                FROM public.access_tokens
                WHERE owner_kind = 'user' AND owner_id = $1 AND kind = 'personal'
                  AND ($2::uuid IS NULL OR id < $2)
                ORDER BY id DESC LIMIT $3
                """,
                tenant.user_id,
                before,
                limit,
            )
            if not rows:
                return []
            grants = await self._grants(connection, tenant.user_id, [row["id"] for row in rows])
        return [
            TokenListing(TokenInfo(**dict(row)), tuple(grants.get(row["id"], ()))) for row in rows
        ]

    @tenant_query
    async def create_token(
        self, tenant: TenantContext, draft: TokenDraft, *, work: UnitOfWork | None = None
    ) -> TokenWriteResult:
        owner, info = tenant.user_id, draft.info
        async with _tenant_work(self._database, tenant, work) as unit:
            connection = unit.connection_for(self._database, tenant)
            browser = await PostgresMfaStore._lock_session(
                connection, owner, draft.session_id, info.created_at, recent=True
            )
            if isinstance(browser, str):
                return "step_up_required" if browser == "step_up_required" else "unauthenticated"
            scopes = draft.writable_scopes(tenant)
            if scopes is None:
                return "scope_forbidden"
            if scopes:
                rows = await connection.fetch(
                    "SELECT id FROM public.scopes WHERE id = ANY($1::text[]) AND status = 'active'",
                    sorted(scopes),
                )
                if {row["id"] for row in rows} != scopes:
                    return "scope_forbidden"
            inserted = await connection.fetchval(
                """
                INSERT INTO public.access_tokens
                    (id, owner_kind, owner_id, kind, name, prefix, secret_hash, key_id,
                     created_at, expires_at, created_by_session)
                VALUES ($1, 'user', $2, 'personal', $3, $4, $5, $6, $7, $8, $9)
                ON CONFLICT (prefix) DO NOTHING RETURNING id
                """,
                info.id,
                owner,
                info.name,
                info.prefix,
                draft.secret_hash,
                draft.key_id,
                info.created_at,
                info.expires_at,
                draft.session_id,
            )
            if inserted is None:
                return "prefix_conflict"
            await connection.executemany(
                """
                INSERT INTO public.token_grants
                    (id, owner_kind, owner_id, token_id, scope_pattern, ops, confirm)
                VALUES ($1, 'user', $2, $3, $4, $5, $6)
                """,
                [
                    (gid, owner, info.id, g.scope_pattern, g.ops, g.confirm)
                    for gid, g in draft.grants
                ],
            )
            await self._events.append(
                tenant, account_event(owner, "token.created", {"token_id": str(info.id)}), uow=unit
            )
            return "done"

    @tenant_query
    async def revoke_token(
        self,
        tenant: TenantContext,
        token_id: UUID,
        session_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> TokenWriteResult:
        owner = tenant.user_id
        async with _tenant_work(self._database, tenant, work) as unit:
            connection = unit.connection_for(self._database, tenant)
            if isinstance(
                await PostgresMfaStore._lock_session(connection, owner, session_id, now), str
            ):
                return "unauthenticated"
            revoked = await connection.fetchval(
                """
                UPDATE public.access_tokens SET revoked_at = $3
                WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
                  AND kind = 'personal' AND revoked_at IS NULL RETURNING id
                """,
                owner,
                token_id,
                now,
            )
            if revoked is None:
                return "not_found"
            await self._events.append(
                tenant, account_event(owner, "token.revoked", {"token_id": str(token_id)}), uow=unit
            )
            return "done"

    @tenant_query
    async def touch_token(self, tenant: TenantContext, token_id: UUID, now: datetime) -> None:
        async with self._database.tenant_transaction(tenant) as connection:
            await connection.execute(
                """
                UPDATE public.access_tokens SET last_used_at = $3
                WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2 AND kind = 'personal'
                  AND revoked_at IS NULL AND expires_at > $3
                  AND (last_used_at IS NULL OR last_used_at <= $4)
                """,
                tenant.user_id,
                token_id,
                now,
                now - TOKEN_TOUCH_INTERVAL,
            )

    @tenant_query
    async def record_access_denied(
        self, tenant: TenantContext, token_id: UUID, event: EventDraft, now: datetime
    ) -> None:
        key = f"access-denied:{token_id}:{event.payload['reason']}"
        window = now.replace(second=0, microsecond=0)
        async with self._database.unit_of_work(tenant) as unit:
            connection = unit.connection_for(self._database, tenant)
            first = await connection.fetchval(
                """
                INSERT INTO auth.rate_buckets (key, window_start, hits)
                SELECT $3, $4, 1 FROM public.access_tokens
                WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
                ON CONFLICT (key, window_start) DO NOTHING RETURNING hits
                """,
                tenant.user_id,
                token_id,
                key,
                window,
            )
            if first is not None:
                await self._events.append(tenant, event, uow=unit)


_LIST_MANAGED_USERS = f"""
    SELECT {_MANAGED_COLUMNS},
      (SELECT max(s.last_seen_at) FROM auth.login_sessions s WHERE s.user_id = users.id)
        AS last_seen_at
    FROM auth.users
    WHERE ($1::text IS NULL OR status = $1) AND ($2::uuid IS NULL OR id < $2)
    ORDER BY id DESC LIMIT $3
"""
_LOCK_MANAGED_USER = (
    f"SELECT {_USER_COLUMNS} FROM auth.users WHERE id = $1 AND (NOT is_admin OR $2) FOR UPDATE"
)
_RETIRE_MANAGED_SESSIONS = """
    UPDATE auth.login_sessions SET revoked_at = $2
    WHERE user_id = $1 AND revoked_at IS NULL
"""


class PostgresManagementStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events
        self._admin = PostgresInstanceAdmin(database)

    @asynccontextmanager
    async def _operation(
        self, actor: AdminSession, *, recent: bool = False, work: UnitOfWork | None = None
    ) -> AsyncIterator[tuple[DatabaseUnitOfWork, Connection]]:
        async with _tenant_work(self._database, actor.tenant, work) as unit:
            connection = unit.connection_for(self._database, actor.tenant)
            identity = await PostgresMfaStore._lock_session(
                connection, actor.tenant.user_id, actor.session_id, actor.now, recent=recent
            )
            if isinstance(identity, str):
                raise ManagementDenied(
                    "step_up_required" if identity == "step_up_required" else "unauthenticated"
                )
            user, _ = identity
            if not user.is_admin:
                raise ManagementDenied("forbidden")
            if not user.mfa_enabled and requires_mfa(
                (await self._admin.registration_policy(work=unit)).mfa_required, is_admin=True
            ):
                raise ManagementDenied("mfa_required")
            yield unit, connection

    async def _audit(
        self,
        work: DatabaseUnitOfWork,
        actor: AdminSession,
        event: str,
        metadata: Mapping[str, JsonValue],
    ) -> None:
        draft = management_event(actor.tenant.user_id, event, metadata)
        await self._events.append(actor.tenant, draft, uow=work)

    @staticmethod
    async def _lock_target(
        connection: Connection,
        user_id: UUID,
        actor: UUID | None = None,
        action: ManagementAction | None = None,
    ) -> UserRecord:
        # The actor's own row is already locked, so two administrators who demote
        # each other cannot both succeed and leave the instance without one.
        row = await connection.fetchrow(_LOCK_MANAGED_USER, user_id, action == "demote")
        if row is None and await connection.fetchval(
            "SELECT EXISTS (SELECT FROM auth.users WHERE id = $1 AND is_admin AND status <> 'deleted')",
            user_id,
        ):
            raise ManagementDenied("forbidden")
        return check_managed_user(_user(row) if row is not None else None, actor, action)

    async def settings(self, actor: AdminSession) -> RegistrationPolicy:
        async with self._operation(actor) as (unit, _):
            return await self._admin.registration_policy(work=unit)

    async def update_settings(
        self,
        actor: AdminSession,
        version: int,
        changes: Mapping[str, str],
        *,
        work: UnitOfWork | None = None,
    ) -> RegistrationPolicy:
        async with self._operation(actor, recent=True, work=work) as (unit, _):
            updated = await self._admin.update_settings(version, changes, work=unit)
            if updated is None:
                raise ManagementDenied("version_conflict")
            await self._audit(
                unit, actor, "instance.settings_changed", {"settings_version": updated}
            )
            return await self._admin.registration_policy(work=unit)

    async def list_invites(
        self, actor: AdminSession, limit: int, before: UUID | None
    ) -> list[Invite]:
        validate_scope_limit(limit)
        async with self._operation(actor) as (unit, _):
            return await self._admin.invite_page(limit, before, work=unit)

    async def issue_invite(
        self,
        actor: AdminSession,
        invite_id: UUID,
        code_hash: bytes,
        expires_at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Invite:
        async with self._operation(actor, recent=True, work=work) as (unit, _):
            result = await self._admin.issue_timed_invite(
                invite_id, code_hash, actor.tenant.user_id, actor.now, expires_at, work=unit
            )
            await self._audit(
                unit, actor, "registration.invite_issued", {"invitation_id": str(invite_id)}
            )
            return result

    async def revoke_invite(
        self, actor: AdminSession, invite_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._operation(actor, recent=True, work=work) as (unit, _):
            if not await self._admin.revoke_timed_invite(invite_id, actor.now, work=unit):
                raise ManagementDenied("not_found")
            await self._audit(
                unit, actor, "registration.invite_revoked", {"invitation_id": str(invite_id)}
            )

    async def list_users(
        self, actor: AdminSession, limit: int, before: UUID | None, status: UserStatus | None
    ) -> list[ManagedUser]:
        validate_scope_limit(limit)
        async with self._operation(actor) as (_, connection):
            rows = await connection.fetch(_LIST_MANAGED_USERS, status, before, limit)
            return [ManagedUser(**dict(row)) for row in rows]

    async def create_user(
        self, actor: AdminSession, user: UserRecord, *, work: UnitOfWork | None = None
    ) -> ManagedUser:
        if user.is_admin or user.status != "active":
            raise ManagementDenied("forbidden")
        async with self._operation(actor, recent=True, work=work) as (unit, connection):
            await PostgresAuthStore._insert_user(connection, user)
            await self._audit(unit, actor, "user.registered", {"user_id": str(user.id)})
            return ManagedUser.from_account(user)

    async def change_user(
        self,
        actor: AdminSession,
        user_id: UUID,
        action: ManagementAction,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self._operation(actor, recent=True, work=work) as (unit, connection):
            user = await self._lock_target(connection, user_id, actor.tenant.user_id, action)
            change = account_change(user, action)
            if action == "reset_mfa":
                await connection.execute("DELETE FROM auth.credentials WHERE user_id = $1", user_id)
            await connection.execute(
                """
                UPDATE auth.users SET status = $2, updated_at = $3,
                  approved_at = CASE WHEN $4 THEN $3 ELSE approved_at END,
                  deleted_at = CASE WHEN $2 = 'deleted' THEN $3 ELSE deleted_at END,
                  mfa_enabled = CASE WHEN $5 THEN false ELSE mfa_enabled END,
                  is_admin = $6
                WHERE id = $1
                """,
                user_id,
                change.status,
                actor.now,
                action == "approve",
                action == "reset_mfa",
                change.is_admin,
            )
            if change.retire_access:
                await connection.execute(_RETIRE_MANAGED_SESSIONS, user_id, actor.now)
                await connection.execute(
                    "UPDATE auth.one_time_tokens SET used_at = $2 WHERE user_id = $1 AND used_at IS NULL",
                    user_id,
                    actor.now,
                )
                await self._admin.retire_account_tokens(
                    actor.session_id, user_id, actor.now, work=unit
                )
            await self._audit(unit, actor, change.event, {"user_id": str(user_id)})

    async def issue_reset(
        self,
        actor: AdminSession,
        user_id: UUID,
        link: RecoveryLink,
        *,
        work: UnitOfWork | None = None,
    ) -> str:
        async with self._operation(actor, recent=True, work=work) as (unit, connection):
            user = await self._lock_target(connection, user_id)
            if user.status != "active":
                raise ManagementDenied("state_conflict")
            await connection.execute(
                "UPDATE auth.one_time_tokens SET used_at = $2 "
                "WHERE user_id = $1 AND purpose = 'reset_password' AND used_at IS NULL",
                user_id,
                actor.now,
            )
            await PostgresAuthStore._insert_one_time(
                connection,
                link.id,
                user_id,
                "reset_password",
                link.token_hash,
                link.issued_at,
                link.expires_at,
            )
            await self._audit(unit, actor, "password.reset_link_issued", {"user_id": str(user_id)})
            return user.email


async def lock_active_owner(conn: Connection, user: UUID) -> bool:
    """Serialize new automated work with account suspension and deletion."""
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM auth.users WHERE id=$1 AND status='active' FOR SHARE", user
        )
    )


class PostgresNightSchedule:
    """Use PostgreSQL's account time zones, including non-integral UTC offsets."""

    def __init__(self, database: Database):
        self._database = database

    async def due(
        self, hour: datetime, after: UUID | None, catch_up: bool
    ) -> list[tuple[Night, datetime]]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(
                """
                SELECT id,day,at,maintenance_hour
                FROM admin.due_memory_maintenance($1,$2,$3,$4) ORDER BY id
            """,
                hour,
                after,
                catch_up,
                PAGE,
            )
        return [(Night(row["id"], row["day"], row["maintenance_hour"]), row["at"]) for row in rows]

    async def active(self, user: UUID) -> bool:
        async with self._database.unscoped_transaction() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT 1 FROM auth.users WHERE id=$1 AND status='active'", user
                )
            )
