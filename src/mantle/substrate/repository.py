"""PostgreSQL implementation of the scope persistence contract."""

from mantle.core.tenancy import TenantContext

from .database import TenantRepository
from .protocol import require_tenant, validate_scope_limit
from .registry import tenant_query


class PostgresScopeRepository(TenantRepository):
    @tenant_query
    async def list_ids(self, context: TenantContext | None, *, limit: int = 50) -> list[str]:
        tenant = require_tenant(context)
        validate_scope_limit(limit)
        async with self.transaction(tenant) as connection:
            rows = await connection.fetch(
                "SELECT id FROM public.scopes ORDER BY id LIMIT $1", limit
            )
        return [str(row["id"]) for row in rows]
