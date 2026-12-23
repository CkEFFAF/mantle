"""W-08 tenant memory access records. The contract accepts identifiers, never memory text."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import Owner, UnitOfWork

type AccessActorKind = Literal["user", "bot", "member_bot", "system", "token"]
type AccessContextKind = Literal["run", "task", "routine", "conversation", "import", "maintenance"]
type AccessOp = Literal[
    "recall",
    "read",
    "write",
    "edit",
    "share",
    "propose",
    "approve",
    "reject",
    "reveal_sensitive",
    "export",
    "forget",
]
type AccessDecision = Literal["allow", "deny", "ask", "approved_once", "approved_always"]
type AccessReason = Literal[
    "sensitive_requires_approval",
    "reader_not_allowed",
    "audit_export",
    "compiler_candidates",
    "visibility_check",
    "learning_projection",
]
type AccessCursor = tuple[datetime, UUID]

MAX_MEMORY_IDS = 32
RETENTION_DAYS = 180


class AccessGroupNotFound(LookupError):
    """The workspace has no current membership for this tenant."""


class AccessForbidden(PermissionError):
    """The tenant may not append this owner's or actor's access."""


@dataclass(frozen=True, slots=True)
class AccessActor:
    kind: AccessActorKind
    id: UUID
    user_id: UUID | None = None

    def belongs_to(self, user_id: UUID) -> bool:
        if self.kind == "user":
            return self.id == user_id and self.user_id in (None, user_id)
        return self.kind in ("bot", "member_bot", "token") and self.user_id == user_id


@dataclass(frozen=True, slots=True)
class AccessContext:
    kind: AccessContextKind
    id: UUID


@dataclass(frozen=True, slots=True)
class AccessEntry:
    id: UUID
    owner: Owner
    at: datetime
    actor: AccessActor
    op: AccessOp
    memory_ids: tuple[UUID, ...] = ()
    scope_id: str | None = None
    context: AccessContext | None = None
    decision: AccessDecision = "allow"
    reason: AccessReason | None = None

    def __post_init__(self) -> None:
        if self.at.utcoffset() is None:
            raise ValueError("Access time must include a time zone")
        if self.scope_id is not None:
            root = f"{self.owner.kind}:{self.owner.id}"
            if len(self.scope_id) > 1024 or (
                self.scope_id != root and not self.scope_id.startswith(root + "/")
            ):
                raise ValueError("Memory access scope must belong to the entry owner")
        if len(self.memory_ids) > MAX_MEMORY_IDS:
            raise ValueError("An access log row can contain at most 32 memory ids")
        if self.reason not in (
            None,
            "sensitive_requires_approval",
            "reader_not_allowed",
            "audit_export",
            "compiler_candidates",
            "visibility_check",
            "learning_projection",
        ):
            raise ValueError("Unknown memory access reason")


@dataclass(frozen=True, slots=True)
class AccessFilter:
    actor: UUID | None = None
    op: AccessOp | None = None
    memory_id: UUID | None = None
    start: datetime | None = None
    end: datetime | None = None
    group_id: UUID | None = None


class MemoryAccessLog(Protocol):
    async def append(
        self, ctx: TenantContext, entry: AccessEntry, *, work: UnitOfWork | None = None
    ) -> None: ...

    async def page(
        self,
        ctx: TenantContext,
        filters: AccessFilter,
        *,
        before: AccessCursor | None = None,
        limit: int = 101,
        work: UnitOfWork | None = None,
    ) -> list[AccessEntry]: ...


def validate_page(filters: AccessFilter, before: AccessCursor | None, limit: int) -> None:
    if not 1 <= limit <= 101:
        raise ValueError("Memory access log pages require a limit from 1 to 101")
    for stamp in (filters.start, filters.end, before[0] if before else None):
        if stamp is not None and stamp.utcoffset() is None:
            raise ValueError("Memory access log bounds must include a time zone")
