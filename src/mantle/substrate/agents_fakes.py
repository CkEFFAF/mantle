from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .agents_protocol import Adapter, AgentMissing, AgentSession


class InMemoryAgentStore:
    def __init__(
        self,
        owns: Callable[[TenantContext, UUID], bool],
        live: Callable[[TenantContext, AgentSession], bool],
    ) -> None:
        self.owns = owns
        self.live = live
        self.items: dict[tuple[UUID, UUID, str], Adapter] = {}
        self.history: dict[tuple[UUID, UUID], AgentSession] = {}

    async def refresh(
        self, ctx: TenantContext, device: UUID, items: list[Adapter], at: datetime
    ) -> None:
        if not self.owns(ctx, device):
            raise AgentMissing
        for item in await self.installs(ctx, device):
            if item.detected_at <= at:
                self.items[ctx.user_id, device, item.adapter] = replace(
                    item, available=False, detected_at=at
                )
        for item in items:
            key = ctx.user_id, device, item.adapter
            old = self.items.get(key)
            if old is None or old.detected_at <= at:
                self.items[key] = replace(item, id=old.id if old else item.id, detected_at=at)

    async def installs(self, ctx: TenantContext, device: UUID) -> list[Adapter]:
        return sorted(
            [a for (owner, d, _), a in self.items.items() if owner == ctx.user_id and d == device],
            key=lambda a: a.adapter,
        )

    async def start(self, ctx: TenantContext, session: AgentSession) -> None:
        if (
            not self.live(ctx, session)
            or not any(
                a.id == session.install_id and a.available and owner == ctx.user_id
                for (owner, _, _), a in self.items.items()
            )
            or any(
                owner == ctx.user_id
                and (
                    s.id == session.id
                    or (
                        s.status == "running"
                        and (s.run_id, s.lease_epoch, s.install_id)
                        == (session.run_id, session.lease_epoch, session.install_id)
                    )
                )
                for (owner, _), s in self.history.items()
            )
        ):
            raise AgentMissing
        self.history[ctx.user_id, session.id] = session

    async def finish(self, ctx: TenantContext, session: AgentSession) -> None:
        old = self.history.get((ctx.user_id, session.id))
        if (
            not old
            or old.status != "running"
            or old.run_id != session.run_id
            or old.install_id != session.install_id
            or old.lease_epoch != session.lease_epoch
            or not self.live(ctx, session)
        ):
            raise AgentMissing
        self.history[ctx.user_id, session.id] = session

    async def sessions(self, ctx: TenantContext, device: UUID) -> list[AgentSession]:
        ids = {a.id for a in await self.installs(ctx, device)}
        return sorted(
            [
                s
                for (owner, _), s in self.history.items()
                if owner == ctx.user_id and s.install_id in ids
            ],
            key=lambda s: (s.started_at, s.id),
            reverse=True,
        )[:50]
