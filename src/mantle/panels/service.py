"""Present preferences only for panels available in this installation."""

from dataclasses import dataclass
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.panels_protocol import PanelLayout, PanelStore, PanelUpdate, Sidebar


@dataclass(frozen=True, slots=True)
class PanelService:
    store: PanelStore
    clock: Clock
    files: bool

    async def read(self, ctx: TenantContext, bot_id: UUID) -> Sidebar:
        return await self.store.read(ctx, bot_id, self.clock.now(), files=self.files)

    async def configure(self, ctx: TenantContext, bot_id: UUID, change: PanelUpdate) -> PanelLayout:
        if not self.files and not any(
            p.panel != "files" and p.config.visible for p in change.panels
        ):
            raise ValueError("No available panel")
        return await self.store.configure(ctx, bot_id, change)
