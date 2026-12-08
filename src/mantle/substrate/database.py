"""PostgreSQL connections and tenant-scoped transactions."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg

from mantle.core.tenancy import TenantContext

from .protocol import require_tenant


@asynccontextmanager
async def _connect(dsn: str) -> AsyncIterator[asyncpg.Connection]:
    if dsn.startswith("postgresql+psycopg://"):
        dsn = "postgresql://" + dsn.removeprefix("postgresql+psycopg://")
    connection = await asyncpg.connect(dsn, timeout=5, command_timeout=5)
    try:
        yield connection
    finally:
        await connection.close(timeout=5)


async def check_database(dsn: str) -> bool:
    """Check that the application role can reach the migrated database."""
    try:
        async with _connect(dsn) as connection:
            return bool(
                await connection.fetchval(
                    """
                    SELECT current_user = 'mantle_app' AND session_user = 'mantle_app'
                        AND NOT rolsuper AND NOT rolbypassrls
                        AND to_regclass('public.scopes') IS NOT NULL
                    FROM pg_roles WHERE rolname = current_user
                    """
                )
            )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
        return False


class TenantRepository:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @asynccontextmanager
    async def transaction(self, context: TenantContext | None) -> AsyncIterator[asyncpg.Connection]:
        tenant = require_tenant(context)
        async with _connect(self._dsn) as connection, connection.transaction():
            is_app_role = await connection.fetchval(
                """
                SELECT current_user = 'mantle_app' AND session_user = 'mantle_app',
                       set_config('mantle.user_id', $1::text, true),
                       set_config('mantle.group_ids', ($2::uuid[])::text, true)
                """,
                str(tenant.user_id),
                tenant.group_ids,
            )
            if not is_app_role:
                raise RuntimeError("Tenant repositories require the mantle_app database role")
            yield connection
