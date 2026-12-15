"""In-memory panel fixture with the same ownership, visibility and revision checks."""

from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .bots_protocol import BotNotFound, bot_event
from .events_fakes import InMemoryEventLog
from .panels_protocol import PanelLayout, PanelUpdate, Sidebar, StaleLayout


class InMemoryPanelStore:
    def __init__(self, events: InMemoryEventLog) -> None:
        self.events = events
        self.snapshots: dict[tuple[UUID, UUID], Sidebar] = {}

    def _get(self, ctx: TenantContext, bot_id: UUID) -> Sidebar:
        try:
            return self.snapshots[ctx.user_id, bot_id]
        except KeyError:
            raise BotNotFound from None

    async def read(
        self, ctx: TenantContext, bot_id: UUID, now: datetime, *, files: bool
    ) -> Sidebar:
        state = self._get(ctx, bot_id)
        fields: dict[str, object] = {}
        for entry in state.layout.panels:
            name = entry.panel
            if not entry.config.visible or (name == "files" and not files):
                fields[name] = None if name == "usage" else ()
                if name == "questions":
                    fields["approvals"] = ()
            elif name in ("records", "custom"):
                fields[name] = tuple(
                    row
                    for row in state.records
                    if not entry.config.record_type or row.kind == entry.config.record_type
                )[:8]
        return state.model_copy(update=fields, deep=True)

    async def configure(self, ctx: TenantContext, bot_id: UUID, change: PanelUpdate) -> PanelLayout:
        async with self.events.unit_of_work(ctx) as unit:
            state = self._get(ctx, bot_id)
            if state.layout.revision != change.revision_id:
                raise StaleLayout
            layout = PanelLayout(panels=change.panels)
            await self.events.append(ctx, bot_event(ctx, bot_id, "bot.updated"), uow=unit)
            self.snapshots[ctx.user_id, bot_id] = state.model_copy(
                update={"layout": layout, "revision_id": layout.revision}
            )
            return layout
