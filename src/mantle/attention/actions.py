"""Browser activity feed and version-safe reversals."""

from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.actions_protocol import Action, ActionStore, ActorKind, Apply, Cursor
from mantle.substrate.protocol import UnitOfWork


class History:
    def __init__(self, store: ActionStore, clock: Clock) -> None:
        self.store = store
        self.clock = clock

    async def page(
        self,
        ctx: TenantContext,
        scope: str | None,
        actor: ActorKind | None,
        before: Cursor | None,
        limit: int,
    ) -> tuple[list[Action], str | None]:
        rows = await self.store.page(ctx, scope=scope, actor=actor, before=before, limit=limit + 1)
        if len(rows) <= limit:
            return rows, None
        last = rows[limit - 1]
        return rows[:limit], f"{last.created_at.isoformat()}|{last.id}"

    async def undo(
        self, ctx: TenantContext, key: UUID, apply: Apply, *, work: UnitOfWork | None = None
    ) -> None:
        await self.store.undo(ctx, key, self.clock.now(), apply, work=work)
