from collections.abc import Mapping, Sequence
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .device_activity_protocol import DeviceWork, LinkChange


class InMemoryDeviceActivity:
    def __init__(self) -> None:
        self.work: list[tuple[UUID, DeviceWork]] = []
        self.changes: list[tuple[UUID, UUID, LinkChange]] = []

    async def recent(
        self, ctx: TenantContext, device_id: UUID, limit: int = 50
    ) -> Sequence[DeviceWork]:
        rows = [w for owner, w in self.work if owner == ctx.user_id and w.device_id == device_id]
        return sorted(rows, key=lambda w: (w.started_at, w.id), reverse=True)[:limit]

    async def link_changes(
        self, ctx: TenantContext, device_id: UUID, limit: int = 20
    ) -> Sequence[LinkChange]:
        rows = [c for owner, d, c in self.changes if owner == ctx.user_id and d == device_id]
        return sorted(rows, key=lambda c: c.at, reverse=True)[:limit]

    async def running(self, ctx: TenantContext) -> Mapping[UUID, DeviceWork]:
        found: dict[UUID, DeviceWork] = {}
        rows = [w for owner, w in self.work if owner == ctx.user_id and w.active]
        for item in sorted(rows, key=lambda w: (w.started_at, w.id)):
            found[item.device_id] = item
        return found
