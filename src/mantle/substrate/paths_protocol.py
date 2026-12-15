"""Owner-visible connections between devices, distinct from a live v4 session."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type LinkKind = Literal["ssh", "lan", "relay"]
type LinkStatus = Literal["pending", "online", "unavailable"]


class LinkMissing(Exception):
    """No such link or endpoint for this user."""


class LinkConflict(Exception):
    """Conflicting alias, target or stale measurement."""


@dataclass(frozen=True, slots=True)
class PathLink:
    id: UUID
    from_device: UUID
    to_device: UUID | None
    kind: LinkKind
    alias: str
    created_at: datetime
    status: LinkStatus = "pending"
    last_probe_at: datetime | None = None
    rtt_ms: float | None = None
    bandwidth_mbps: float | None = None


class PathStore(Protocol):
    async def links(self, ctx: TenantContext) -> list[PathLink]:
        raise NotImplementedError

    async def add(self, ctx: TenantContext, link: PathLink) -> PathLink:
        raise NotImplementedError

    async def probe(
        self,
        ctx: TenantContext,
        link: UUID,
        target: UUID | None,
        status: LinkStatus,
        now: datetime,
        rtt: float | None,
        bandwidth: float | None = None,
    ) -> PathLink:
        raise NotImplementedError

    async def rate(
        self, ctx: TenantContext, link: UUID, target: UUID, stamp: datetime, mbps: float
    ) -> bool:
        raise NotImplementedError

    async def remove(self, ctx: TenantContext, link: UUID) -> None:
        raise NotImplementedError
