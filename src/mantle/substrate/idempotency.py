"""PostgreSQL claim and result storage for idempotent requests."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from .database import Connection, Database, DatabaseUnitOfWork
from .idempotency_protocol import (
    IdempotencyEntry,
    IdempotencyScope,
    StoredResponse,
    validate_idempotency_key,
)
from .registry import tenant_query


class _PostgresHeldKey:
    def __init__(
        self, work: DatabaseUnitOfWork, connection: Connection, scope: IdempotencyScope, key: str
    ) -> None:
        self._work = work
        self._connection = connection
        self._scope = scope
        self._key = key

    @property
    def work(self) -> DatabaseUnitOfWork:
        return self._work

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        async with self._connection.transaction():
            yield

    async def lookup(self, now: datetime) -> IdempotencyEntry | None:
        row = await self._connection.fetchrow(
            """
            SELECT request_hash, expires_at, status_code, response
            FROM public.idempotency_keys
            WHERE scope_key = $1 AND key = $2 AND expires_at > $3
            """,
            self._scope.key,
            self._key,
            now,
        )
        if row is None:
            return None
        response = None
        if row["status_code"] is not None:
            response = StoredResponse(row["status_code"], row["response"])
        return IdempotencyEntry(row["request_hash"], row["expires_at"], response)

    async def claim(self, digest: bytes, expires_at: datetime) -> None:
        owner = self._scope.owner
        await self._connection.execute(
            """
            INSERT INTO public.idempotency_keys (owner_kind, owner_id, scope_key, key,
                                                request_hash, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (scope_key, key) DO UPDATE SET request_hash = EXCLUDED.request_hash,
                expires_at = EXCLUDED.expires_at, status_code = NULL, response = NULL
            """,
            owner.kind,
            owner.id,
            self._scope.key,
            self._key,
            digest,
            expires_at,
        )

    async def finish(self, response: StoredResponse) -> None:
        await self._connection.execute(
            """
            UPDATE public.idempotency_keys
            SET status_code = $3, response = COALESCE($4::jsonb, 'null'::jsonb)
            WHERE scope_key = $1 AND key = $2
            """,
            self._scope.key,
            self._key,
            response.status,
            response.body,
        )


class PostgresIdempotencyStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    @asynccontextmanager
    async def hold(
        self, scope: IdempotencyScope, key: str
    ) -> AsyncIterator[_PostgresHeldKey | None]:
        validate_idempotency_key(key)
        unit = (
            self._database.unscoped_unit_of_work()
            if scope.tenant is None
            else self._database.unit_of_work(scope.tenant)
        )
        async with unit as work:
            connection = work.connection_for(self._database, scope.tenant)
            if scope.tenant is None:
                await connection.fetchval(
                    "SELECT pg_catalog.set_config('mantle.idempotency_scope', $1, true)", scope.key
                )
            locked = await connection.fetchval(
                """
                SELECT pg_catalog.pg_try_advisory_xact_lock(
                    pg_catalog.hashtextextended($1 || ':' || $2, 47631106)
                )
                """,
                scope.key,
                key,
            )
            yield _PostgresHeldKey(work, connection, scope, key) if locked else None
