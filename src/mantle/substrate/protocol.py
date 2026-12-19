"""The persistence contract exposed to other Mantle packages."""

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import GLOBAL_OWNER_ID, TenantContext

type OwnerKind = Literal["user", "group", "global"]


@dataclass(frozen=True, slots=True)
class Owner:
    """The owner kind and identifier stored together on a tenant row."""

    kind: OwnerKind
    id: UUID

    def __post_init__(self) -> None:
        if self.kind not in ("user", "group", "global"):
            raise ValueError("Unknown owner kind")
        if not isinstance(self.id, UUID):
            raise TypeError("Owner id must be a UUID")
        if self.kind == "global" and self.id != GLOBAL_OWNER_ID:
            raise ValueError("Global owners must use the nil UUID")

    @classmethod
    def user(cls, owner_id: UUID) -> "Owner":
        return cls("user", owner_id)

    @classmethod
    def group(cls, owner_id: UUID) -> "Owner":
        return cls("group", owner_id)

    @classmethod
    def global_(cls) -> "Owner":
        return cls("global", GLOBAL_OWNER_ID)


@dataclass(frozen=True, slots=True)
class ScopeOwner:
    id: str
    owner: Owner


class ScopeRepository(Protocol):
    async def list_ids(self, context: TenantContext | None, *, limit: int = 50) -> list[str]:
        """List the context's visible scope IDs, ordered by identifier."""


class MissingTenantContext(RuntimeError):
    """A tenant query was attempted without the request's tenant context."""


class InvalidUnitOfWork(RuntimeError):
    """A repository was given an inactive or mismatched transaction."""


class UnitOfWork(Protocol):
    @property
    def tenant(self) -> TenantContext | None: ...


def require_tenant(context: TenantContext | None) -> TenantContext:
    if context is None:
        raise MissingTenantContext("A tenant context is required for repository queries")
    return context


def validate_scope_limit(limit: int) -> None:
    # Routes accept pages of up to 200 and ask the store for one extra row to detect the next page.
    if not 1 <= limit <= 201:
        raise ValueError("Scope list limit must be between 1 and 201")
