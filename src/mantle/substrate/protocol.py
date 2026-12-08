"""The persistence contract exposed to other Mantle packages."""

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext


@dataclass(frozen=True, slots=True)
class ScopeOwner:
    id: str
    owner_kind: Literal["user", "group", "global"]
    owner_id: UUID


class ScopeRepository(Protocol):
    async def list_ids(self, context: TenantContext | None, *, limit: int = 50) -> list[str]:
        """List the context's visible scope IDs, ordered by identifier."""


class MissingTenantContext(RuntimeError):
    """A tenant query was attempted without the request's tenant context."""


def require_tenant(context: TenantContext | None) -> TenantContext:
    if context is None:
        raise MissingTenantContext("A tenant context is required for repository queries")
    return context


def validate_scope_limit(limit: int) -> None:
    if not 1 <= limit <= 200:
        raise ValueError("Scope list limit must be between 1 and 200")
