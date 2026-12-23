"""Personal memory consent, scoped to a version and optionally a single run."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type Decision = Literal["once", "always", "deny", "revoke"]


@dataclass(frozen=True, slots=True)
class MemoryGrant:
    memory_id: UUID
    version: int
    bot_id: UUID
    run_id: UUID | None
    state: Literal["pending", "approved"]
    created_at: datetime


class MemoryGrantStore(Protocol):
    async def request(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        run_id: UUID,
        memory_ids: tuple[UUID, ...],
        now: datetime,
    ) -> bool:
        """Queue at most one batch per live run. Never return memory text."""
        ...

    async def grants(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        memory_id: UUID | None = None,
        roots: tuple[str, ...] | None = None,
    ) -> tuple[MemoryGrant, ...]:
        """Return active approvals and pending decisions to the owner."""
        ...

    async def decide(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        bot_id: UUID,
        decision: Decision,
        now: datetime,
        *,
        run_id: UUID | None = None,
        version: int | None = None,
    ) -> None:
        """Confirm or reject an active request, grant lasting access or revoke both."""
        ...
