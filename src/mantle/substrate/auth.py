"""PostgreSQL implementation of the authentication store (the ``auth`` schema).

This is the only module that may reference the ``auth`` schema in SQL.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg

from .admin import PostgresInstanceAdmin
from .auth_protocol import (
    CREDENTIAL_UPDATABLE,
    SESSION_UPDATABLE,
    USER_UPDATABLE,
    ChallengeRecord,
    CredentialKind,
    CredentialRecord,
    DuplicateUser,
    OneTimePurpose,
    RegistrationDraft,
    RegistrationForbidden,
    SessionRecord,
    UserRecord,
    check_fields,
)
from .database import Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .protocol import InvalidUnitOfWork, UnitOfWork

_USER_COLUMNS = (
    "id, username, email, password_hash, status, created_at, is_admin, email_verified_at, "
    "approved_at, failed_logins, locked_until, mfa_enabled"
)
_SESSION_COLUMNS = (
    "id, user_id, token_hash, csrf_hash, created_at, last_seen_at, idle_expires_at, "
    "absolute_expires_at, step_up_at, mfa_pending, revoked_at, user_agent, client_ip"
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
_USER_BY_LOGIN = (
    f"SELECT {_USER_COLUMNS} FROM auth.users "
    "WHERE username = $1::text::public.citext OR email = $1::text::public.citext"
)
_LIST_USERS = f"SELECT {_USER_COLUMNS} FROM auth.users ORDER BY created_at, id LIMIT $1"
_INSERT_SESSION = (
    f"INSERT INTO auth.login_sessions ({_SESSION_COLUMNS}) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)"
)
_SESSION_BY_HASH = f"SELECT {_SESSION_COLUMNS} FROM auth.login_sessions WHERE token_hash = $1"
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
    ) -> None:
        check_fields(changes, allowed)
        async with self._database.unscoped_transaction() as connection:
            for name, value in changes.items():
                await connection.execute(statements[name], key, value)

    # Users
    async def create_user(self, user: UserRecord, *, work: UnitOfWork | None = None) -> None:
        try:
            async with self._database.unscoped_transaction(work) as connection:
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
    async def create_session(self, session: SessionRecord) -> None:
        async with self._database.unscoped_transaction() as connection:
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
            )

    async def session_by_token_hash(self, token_hash: bytes) -> SessionRecord | None:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow(_SESSION_BY_HASH, token_hash)
        return None if row is None else _session(row)

    async def update_session(self, session_id: UUID, changes: dict[str, object]) -> None:
        await self._update(_SET_SESSION, SESSION_UPDATABLE, session_id, changes)

    async def revoke_session(self, user_id: UUID, session_id: UUID, at: datetime) -> bool:
        async with self._database.unscoped_transaction() as connection:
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
    async def add_credential(self, credential: CredentialRecord) -> None:
        async with self._database.unscoped_transaction() as connection:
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

    async def update_credential(self, credential_id: UUID, changes: dict[str, object]) -> None:
        await self._update(_SET_CREDENTIAL, CREDENTIAL_UPDATABLE, credential_id, changes)

    async def delete_credentials(self, user_id: UUID, kind: CredentialKind) -> int:
        async with self._database.unscoped_transaction() as connection:
            result = await connection.execute(
                "DELETE FROM auth.credentials WHERE user_id = $1 AND kind = $2", user_id, kind
            )
        return _count(result)

    async def use_credential_once(self, user_id: UUID, credential_id: UUID, at: datetime) -> bool:
        async with self._database.unscoped_transaction() as connection:
            result = await connection.execute(
                "UPDATE auth.credentials SET used_at = $3, last_used_at = $3 "
                "WHERE id = $2 AND user_id = $1 AND used_at IS NULL",
                user_id,
                credential_id,
                at,
            )
        return _count(result) == 1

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
        self, challenge_id: UUID, replacement: ChallengeRecord
    ) -> bool:
        if replacement.gap_x != 0:
            raise ValueError("Email challenges require an empty slider position")
        async with self._database.unscoped_transaction() as connection:
            created_id = await connection.fetchval(
                """
                WITH consumed AS (
                    UPDATE auth.slider_challenges
                    SET attempted_at = $3, passed = false, verdict = 'email_fallback'
                    WHERE id = $1 AND binding_hash = $2 AND gap_x > 0
                      AND attempted_at IS NULL AND expires_at > $3
                    RETURNING binding_hash
                )
                INSERT INTO auth.slider_challenges
                    (id, binding_hash, gap_x, created_at, expires_at)
                SELECT $4, binding_hash, 0, $3, $5 FROM consumed
                RETURNING id
                """,
                challenge_id,
                replacement.binding_hash,
                replacement.created_at,
                replacement.id,
                replacement.expires_at,
            )
        return created_id is not None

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
    async def hit(self, key: str, window_start: datetime) -> int:
        async with self._database.unscoped_transaction() as connection:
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
