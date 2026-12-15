from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .paths_protocol import LinkConflict, LinkMissing, LinkStatus, PathLink


class InMemoryPathStore:
    def __init__(self, owns: Callable[[TenantContext, UUID], bool]) -> None:
        self._owns = owns
        self._rows: dict[tuple[UUID, UUID], PathLink] = {}

    async def links(self, ctx: TenantContext) -> list[PathLink]:
        return sorted(
            (edge for (owner, _), edge in self._rows.items() if owner == ctx.user_id),
            key=lambda edge: edge.id,
        )

    async def add(self, ctx: TenantContext, link: PathLink) -> PathLink:
        if not self._owns(ctx, link.from_device) or (
            link.to_device and not self._owns(ctx, link.to_device)
        ):
            raise LinkMissing
        if link.from_device == link.to_device or any(
            edge.id == link.id
            or (edge.from_device, edge.kind, edge.alias)
            == (link.from_device, link.kind, link.alias)
            for edge in await self.links(ctx)
        ):
            raise LinkConflict
        self._rows[ctx.user_id, link.id] = link
        return link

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
        old = self._rows.get((ctx.user_id, link))
        if not old or (target and not self._owns(ctx, target)):
            raise LinkMissing
        if (target and (target == old.from_device or old.to_device not in (None, target))) or (
            old.last_probe_at and old.last_probe_at > now
        ):
            raise LinkConflict
        updated = replace(
            old,
            to_device=old.to_device or target,
            last_probe_at=now,
            status=status,
            rtt_ms=rtt,
            bandwidth_mbps=bandwidth or old.bandwidth_mbps,
        )
        self._rows[ctx.user_id, link] = updated
        return updated

    async def rate(
        self, ctx: TenantContext, link: UUID, target: UUID, stamp: datetime, mbps: float
    ) -> bool:
        row = self._rows.get((ctx.user_id, link))
        if (
            not row
            or (row.status, row.to_device, row.last_probe_at) != ("online", target, stamp)
            or not self._owns(ctx, target)
        ):
            return False
        self._rows[ctx.user_id, link] = replace(row, bandwidth_mbps=mbps)
        return True

    async def remove(self, ctx: TenantContext, link: UUID) -> None:
        if self._rows.pop((ctx.user_id, link), None) is None:
            raise LinkMissing
