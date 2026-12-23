"""In-memory Bot grants backed by the existing Bot and connector stores."""

from uuid import UUID

from mantle.core.tenancy import TenantContext

from .bot_connectors_protocol import (
    BotConnectorConflict,
    BotConnectorGrant,
    BotConnectorNotFound,
    grant_event,
    validate_grant_tools,
)
from .bots_protocol import BotStore
from .connectors_protocol import ConnectorStore
from .events_fakes import InMemoryEventLog


class InMemoryBotConnectorStore:
    def __init__(
        self, bots: BotStore, connectors: ConnectorStore, events: InMemoryEventLog
    ) -> None:
        self._bots = bots
        self._connectors = connectors
        self._events = events
        self._rows: dict[tuple[UUID, UUID, UUID], BotConnectorGrant] = {}

    async def list(self, ctx: TenantContext, bot_id: UUID) -> list[BotConnectorGrant]:
        rows: list[BotConnectorGrant] = []
        for owner_id, linked_bot, connector_id in sorted(self._rows):
            if owner_id == ctx.user_id and linked_bot == bot_id:
                row = await self.get(ctx, bot_id, connector_id)
                if row is not None:
                    rows.append(row)
        return rows

    async def get(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID
    ) -> BotConnectorGrant | None:
        key = (ctx.user_id, bot_id, connector_id)
        row = self._rows.get(key)
        if row is None:
            return None
        if (
            await self._bots.get(ctx, bot_id) is None
            or await self._connectors.get(ctx, connector_id) is None
        ):
            self._rows.pop(key, None)
            return None
        return row

    async def put(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        connector_id: UUID,
        *,
        grant_id: UUID,
        tools: tuple[str, ...],
        connector_version: int,
        if_grant_id: UUID | None,
    ) -> BotConnectorGrant:
        async with self._events.unit_of_work(ctx) as work:
            if await self._bots.get(ctx, bot_id) is None:
                raise BotConnectorNotFound
            connector = await self._connectors.get(ctx, connector_id)
            if connector is None or connector.owner.id != ctx.user_id:
                raise BotConnectorNotFound
            if connector.version != connector_version:
                raise BotConnectorConflict
            selection = validate_grant_tools(
                tools,
                {
                    tool.name
                    for tool in connector.tools
                    if (policy := connector.tool_policy.get(tool.name)) is not None
                    and policy.enabled
                },
            )
            key = (ctx.user_id, bot_id, connector_id)
            previous = self._rows.get(key)
            if (previous.grant_id if previous else None) != if_grant_id or any(
                owner_id == ctx.user_id and row.grant_id == grant_id
                for (owner_id, _, _), row in self._rows.items()
            ):
                raise BotConnectorConflict
            row = BotConnectorGrant(bot_id, connector_id, grant_id, selection)
            await self._events.append(
                ctx,
                grant_event(
                    ctx,
                    bot_id,
                    connector_id,
                    grant_id,
                    "created" if if_grant_id is None else "replaced",
                ),
                uow=work,
            )
            self._rows[key] = row
            return row

    async def delete(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID, *, if_grant_id: UUID
    ) -> None:
        async with self._events.unit_of_work(ctx) as work:
            row = await self.get(ctx, bot_id, connector_id)
            if row is None:
                raise BotConnectorNotFound
            if row.grant_id != if_grant_id:
                raise BotConnectorConflict
            await self._events.append(
                ctx, grant_event(ctx, bot_id, connector_id, if_grant_id, "revoked"), uow=work
            )
            del self._rows[ctx.user_id, bot_id, connector_id]
