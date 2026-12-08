"""Offline implementation of the scope persistence contract."""

from collections.abc import Iterable

from mantle.core.tenancy import TenantContext

from .protocol import ScopeOwner, require_tenant, validate_scope_limit


class InMemoryScopeRepository:
    def __init__(self, scopes: Iterable[ScopeOwner] = ()) -> None:
        self._scopes = {scope.id: scope for scope in scopes}

    async def list_ids(self, context: TenantContext | None, *, limit: int = 50) -> list[str]:
        tenant = require_tenant(context)
        validate_scope_limit(limit)
        return sorted(
            scope.id
            for scope in self._scopes.values()
            if scope.owner.kind == "global"
            or (scope.owner.kind == "user" and scope.owner.id == tenant.user_id)
            or (scope.owner.kind == "group" and scope.owner.id in tenant.group_ids)
        )[:limit]
