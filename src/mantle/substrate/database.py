"""PostgreSQL connection pool and tenant-scoped transactions."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from uuid import UUID

import asyncpg
from asyncpg.pool import PoolConnectionProxy

from mantle.core.protocol import IdSource
from mantle.core.roles import APP_ROLE, SCHEMA_HEAD
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext

from .protocol import InvalidUnitOfWork, UnitOfWork, require_tenant

type Connection = asyncpg.Connection | PoolConnectionProxy
"""A direct connection or one borrowed from the pool; both expose the query methods."""

CONNECTION_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)

_ROLE_CHECK = """
    SELECT current_user = $1 AND session_user = $1 AND NOT rolsuper AND NOT rolbypassrls
    FROM pg_catalog.pg_roles WHERE rolname = current_user
"""


class WrongDatabaseRole(RuntimeError):
    """The connection is not the unprivileged application role."""


class DatabaseUnitOfWork:
    """Bind repository calls to the same tenant transaction."""

    def __init__(
        self, database: "Database", tenant: TenantContext | None, connection: Connection
    ) -> None:
        self._database = database
        self._tenant = tenant
        self._connection: Connection | None = connection

    @property
    def tenant(self) -> TenantContext | None:
        return self._tenant

    def connection_for(self, database: "Database", tenant: TenantContext | None) -> Connection:
        connection = self._connection
        if (
            connection is None
            or database is not self._database
            or tenant != self._tenant
            or not connection.is_in_transaction()
        ):
            raise InvalidUnitOfWork("The unit of work must be active for this database and tenant")
        return connection

    def _release(self) -> None:
        self._connection = None


def asyncpg_dsn(dsn: str) -> str:
    if dsn.startswith("postgresql+psycopg://"):
        return "postgresql://" + dsn.removeprefix("postgresql+psycopg://")
    return dsn


async def _verify_app_role(connection: Connection) -> None:
    if not await connection.fetchval(_ROLE_CHECK, APP_ROLE):
        raise WrongDatabaseRole("Tenant repositories require the mantle_app database role")
    await connection.set_type_codec(
        "jsonb", schema="pg_catalog", encoder=json.dumps, decoder=json.loads, format="text"
    )
    # citext comes from an extension, so asyncpg has no codec for it until one is set. The
    # type is missing only before the first migration, when no query needs it.
    with suppress(ValueError):
        await connection.set_type_codec(
            "citext", schema="public", encoder=str, decoder=str, format="text"
        )


async def _schema_revision(connection: Connection) -> str | None:
    if await connection.fetchval("SELECT to_regclass('public.alembic_version')") is None:
        return None
    versions = await connection.fetch("SELECT version_num FROM public.alembic_version")
    return str(versions[0]["version_num"]) if len(versions) == 1 else None


async def database_revision(dsn: str) -> str | None:
    """Read one revision through a verified app connection, including before upgrade."""
    try:
        connection = await asyncpg.connect(asyncpg_dsn(dsn), timeout=5, command_timeout=5)
    except (*CONNECTION_ERRORS, ValueError):
        return None
    try:
        async with connection.transaction(readonly=True):
            if not await connection.fetchval(_ROLE_CHECK, APP_ROLE):
                return None
            return await _schema_revision(connection)
    except CONNECTION_ERRORS:
        return None
    finally:
        with suppress(*CONNECTION_ERRORS):
            await connection.close(timeout=5)


async def check_database(dsn: str) -> bool:
    """Check with a one-off connection that the app role reaches the current schema."""
    return await database_revision(dsn) == SCHEMA_HEAD


class Database:
    """A pool of application-role connections.

    Each connection proves it is ``mantle_app`` when the pool opens it, so a misconfigured
    URL fails at start-up instead of running tenant queries with the wrong privileges.
    Tenant settings are transaction-local, so they never survive a connection's return
    to the pool.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool
        self.inbox_enabled = False
        self.channels_enabled = False
        self.action_ids: IdSource | None = None
        self.audit_failure: Callable[[], None] | None = None
        self.action_keys: KeyRing | None = None

    @classmethod
    async def open(
        cls,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
        command_timeout: float = 5,
    ) -> "Database":
        """Open a pool. ``command_timeout`` bounds each statement; background work such as
        imports opens its own pool with a longer limit instead of raising this one."""
        pool = await asyncpg.create_pool(
            asyncpg_dsn(dsn),
            min_size=min_size,
            max_size=max_size,
            timeout=5,
            command_timeout=command_timeout,
            init=_verify_app_role,
        )
        if min_size == 0:
            # A pool without warm connections must still authenticate the configured role.
            try:
                async with pool.acquire(timeout=5):
                    pass
            except BaseException:
                pool.terminate()
                raise
        return cls(pool)

    async def close(self) -> None:
        await self._pool.close()

    def pool_sizes(self) -> tuple[int, int]:
        return self._pool.get_size(), self._pool.get_idle_size()

    async def schema_ready(self) -> bool:
        async with self._pool.acquire(timeout=2) as connection:
            return await _schema_revision(connection) == SCHEMA_HEAD

    @asynccontextmanager
    async def tenant_transaction(self, context: TenantContext | None) -> AsyncIterator[Connection]:
        tenant = require_tenant(context)
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.fetchval(
                """
                SELECT set_config('mantle.user_id', $1::text, true),
                       set_config('mantle.group_ids', ($2::uuid[])::text, true),
                       set_config('mantle.group_write_ids', ($3::uuid[])::text, true)
                """,
                str(tenant.user_id),
                tenant.group_ids,
                tenant.group_write_ids,
            )
            yield connection

    @asynccontextmanager
    async def unit_of_work(
        self, context: TenantContext | None, work: UnitOfWork | None = None
    ) -> AsyncIterator[DatabaseUnitOfWork]:
        tenant = require_tenant(context)
        if work is not None:
            if not isinstance(work, DatabaseUnitOfWork):
                raise InvalidUnitOfWork("A PostgreSQL tenant unit of work is required")
            work.connection_for(self, tenant)
            yield work
            return
        async with self.tenant_transaction(tenant) as connection:
            unit = DatabaseUnitOfWork(self, tenant, connection)
            try:
                yield unit
            finally:
                unit._release()

    @asynccontextmanager
    async def unscoped_transaction(
        self, work: UnitOfWork | None = None
    ) -> AsyncIterator[Connection]:
        """A transaction with no tenant settings, for work that happens before sign-in.

        Row-level security still applies, so tenant tables return no rows here. Only the
        instance administration and authentication repositories use it.
        """
        if work is not None:
            if not isinstance(work, DatabaseUnitOfWork):
                raise InvalidUnitOfWork("An unscoped PostgreSQL unit of work is required")
            yield work.connection_for(self, None)
            return
        async with self._pool.acquire() as connection, connection.transaction():
            yield connection

    @asynccontextmanager
    async def unscoped_unit_of_work(self) -> AsyncIterator[DatabaseUnitOfWork]:
        async with self.unscoped_transaction() as connection:
            unit = DatabaseUnitOfWork(self, None, connection)
            try:
                yield unit
            finally:
                unit._release()

    @asynccontextmanager
    async def claimed_user(self, connection: Connection, owner_id: UUID) -> AsyncIterator[None]:
        """Confine writes for a verified pre-authentication claim to one savepoint."""
        if not connection.is_in_transaction():
            raise InvalidUnitOfWork("A verified claim requires a transaction")
        async with connection.transaction():
            bound = await connection.fetchval(
                """
                SELECT pg_catalog.set_config('mantle.user_id', $1, true)
                WHERE NULLIF(pg_catalog.current_setting('mantle.user_id', true), '') IS NULL
                """,
                str(owner_id),
            )
            if bound is None:
                raise InvalidUnitOfWork("A verified claim requires an unscoped transaction")
            yield
            await connection.fetchval("SELECT pg_catalog.set_config('mantle.user_id', '', true)")


class TenantRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    def transaction(self, context: TenantContext | None) -> AbstractAsyncContextManager[Connection]:
        return self._database.tenant_transaction(context)
