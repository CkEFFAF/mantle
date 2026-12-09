"""PostgreSQL instance administration through the admin schema's functions.

The application role has no privileges on the admin tables; every operation is one
SECURITY DEFINER function (migration 0003). These are not tenant queries.
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

import asyncpg

from .admin_protocol import (
    InvalidSetting,
    Invite,
    MfaRequirement,
    RegistrationMode,
    RegistrationPolicy,
    validate_settings_patch,
)
from .database import Connection, Database, DatabaseUnitOfWork
from .protocol import UnitOfWork


class PostgresInstanceAdmin:
    def __init__(self, database: Database) -> None:
        self._database = database

    @asynccontextmanager
    async def _connection(self, work: UnitOfWork | None) -> AsyncIterator[Connection]:
        if isinstance(work, DatabaseUnitOfWork):
            yield work.connection_for(self._database, work.tenant)
        else:
            async with self._database.unscoped_transaction(work) as connection:
                yield connection

    async def registration_policy(self, *, work: UnitOfWork | None = None) -> RegistrationPolicy:
        async with self._connection(work) as connection:
            row = await connection.fetchrow("SELECT * FROM admin.registration_policy()")
        if row is None:
            raise RuntimeError("Instance settings are missing")
        mode: RegistrationMode = row["registration_mode"]
        mfa: MfaRequirement = row["mfa_required"]
        return RegistrationPolicy(mode, mfa, row["has_admin"], row["settings_version"])

    async def claim_first_admin(self, user_id: UUID, *, work: UnitOfWork | None = None) -> bool:
        async with self._database.unscoped_transaction(work) as connection:
            return bool(await connection.fetchval("SELECT admin.claim_first_admin($1)", user_id))

    async def update_settings(
        self, expected_version: int, patch: Mapping[str, str], *, work: UnitOfWork | None = None
    ) -> int | None:
        validate_settings_patch(patch)
        async with self._connection(work) as connection:
            try:
                version = await connection.fetchval(
                    "SELECT admin.update_settings($1, $2::jsonb)",
                    expected_version,
                    dict(patch),
                )
            except asyncpg.InvalidParameterValueError:
                raise InvalidSetting("Invalid instance setting") from None
        return None if version is None else int(version)

    async def issue_invite(
        self, invite_id: UUID, code_hash: bytes, created_by: UUID, expires_at: datetime
    ) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute(
                "SELECT admin.issue_invite($1, $2, $3, $4)",
                invite_id,
                code_hash,
                created_by,
                expires_at,
            )

    async def consume_invite(
        self, code_hash: bytes, user_id: UUID, *, work: UnitOfWork | None = None
    ) -> bool:
        async with self._database.unscoped_transaction(work) as connection:
            return bool(
                await connection.fetchval("SELECT admin.consume_invite($1, $2)", code_hash, user_id)
            )

    async def revoke_invite(self, invite_id: UUID) -> bool:
        async with self._database.unscoped_transaction() as connection:
            return bool(await connection.fetchval("SELECT admin.revoke_invite($1)", invite_id))

    async def list_invites(self, limit: int = 50) -> list[Invite]:
        if not 1 <= limit <= 200:
            raise ValueError("Invite list limit must be between 1 and 200")
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch("SELECT * FROM admin.list_invites($1)", limit)
        return [Invite(**dict(row)) for row in rows]

    async def invite_page(
        self, limit: int, before: UUID | None, *, work: UnitOfWork
    ) -> list[Invite]:
        async with self._connection(work) as connection:
            rows = await connection.fetch("SELECT * FROM admin.list_invites($1, $2)", limit, before)
        return [Invite(**dict(row)) for row in rows]

    async def issue_timed_invite(
        self,
        invite_id: UUID,
        code_hash: bytes,
        actor_id: UUID,
        now: datetime,
        expires_at: datetime,
        *,
        work: UnitOfWork,
    ) -> Invite:
        async with self._connection(work) as connection:
            row = await connection.fetchrow(
                "SELECT * FROM admin.issue_invite($1, $2, $3, $4, $5)",
                invite_id,
                code_hash,
                actor_id,
                now,
                expires_at,
            )
        assert row is not None
        return Invite(**dict(row))

    async def revoke_timed_invite(
        self, invite_id: UUID, now: datetime, *, work: UnitOfWork
    ) -> bool:
        async with self._connection(work) as connection:
            return bool(
                await connection.fetchval("SELECT admin.revoke_invite($1, $2)", invite_id, now)
            )

    async def retire_account_tokens(
        self, session_id: UUID, target_id: UUID, now: datetime, *, work: UnitOfWork
    ) -> None:
        async with self._connection(work) as connection:
            await connection.execute(
                "SELECT admin.retire_account_tokens($1, $2, $3)", session_id, target_id, now
            )
