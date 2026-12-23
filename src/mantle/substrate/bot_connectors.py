"""Tenant-scoped Bot grants, serialized against changes to the connector catalog."""

from uuid import UUID

import asyncpg
from asyncpg import Record

from mantle.core.tenancy import TenantContext

from .bot_connectors_protocol import (
    BotConnectorConflict,
    BotConnectorGrant,
    BotConnectorNotFound,
    grant_event,
    validate_grant_tools,
)
from .database import Database
from .events_protocol import EventLog
from .registry import tenant_query

_LIST = """
    SELECT bot_id, connector_id, grant_id, tools FROM public.bot_connectors
    WHERE owner_id=$1 AND owner_kind='user' AND bot_id=$2
    ORDER BY connector_id
"""
_GET = """
    SELECT bot_id, connector_id, grant_id, tools FROM public.bot_connectors
    WHERE owner_id=$1 AND owner_kind='user' AND bot_id=$2 AND connector_id=$3
"""
_OWNED_BOT = """
    SELECT id FROM public.bots
    WHERE owner_id=$1 AND owner_kind='user' AND id=$2
    FOR KEY SHARE
"""
_LOCK_CONNECTOR = """
    SELECT version, ARRAY(
        SELECT entry->>'name' FROM jsonb_array_elements(tools) AS item(entry)
        WHERE tool_policy -> (entry->>'name') -> 'enabled' = 'true'::jsonb
    ) AS enabled_tools
    FROM public.connectors
    WHERE owner_id=$1 AND owner_kind='user' AND id=$2
    FOR UPDATE
"""
_INSERT = """
    INSERT INTO public.bot_connectors(owner_id,owner_kind,bot_id,connector_id,grant_id,tools)
    VALUES ($1,'user',$2,$3,$4,$5)
    ON CONFLICT (owner_id,owner_kind,bot_id,connector_id) DO NOTHING
    RETURNING bot_id, connector_id, grant_id, tools
"""
_REPLACE = """
    UPDATE public.bot_connectors SET grant_id=$4, tools=$5
    WHERE owner_id=$1 AND owner_kind='user' AND bot_id=$2 AND connector_id=$3
      AND grant_id=$6 AND grant_id<>$4
    RETURNING bot_id, connector_id, grant_id, tools
"""
_DELETE = """
    DELETE FROM public.bot_connectors
    WHERE owner_id=$1 AND owner_kind='user' AND bot_id=$2 AND connector_id=$3 AND grant_id=$4
    RETURNING grant_id
"""


def _grant(row: Record) -> BotConnectorGrant:
    return BotConnectorGrant(
        row["bot_id"], row["connector_id"], row["grant_id"], tuple(row["tools"])
    )


class PostgresBotConnectorStore:
    def __init__(self, database: Database, events: EventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def list(self, ctx: TenantContext, bot_id: UUID) -> list[BotConnectorGrant]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_grant(row) for row in await conn.fetch(_LIST, ctx.user_id, bot_id)]

    @tenant_query
    async def get(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID
    ) -> BotConnectorGrant | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, bot_id, connector_id)
        return _grant(row) if row is not None else None

    @tenant_query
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
        async with self._database.unit_of_work(ctx) as work:
            conn = work.connection_for(self._database, ctx)
            if await conn.fetchval(_OWNED_BOT, ctx.user_id, bot_id) is None:
                raise BotConnectorNotFound
            connector = await conn.fetchrow(_LOCK_CONNECTOR, ctx.user_id, connector_id)
            if connector is None:
                raise BotConnectorNotFound
            if connector["version"] != connector_version:
                raise BotConnectorConflict
            selection = validate_grant_tools(tools, connector["enabled_tools"])
            values = (ctx.user_id, bot_id, connector_id, grant_id, selection)
            try:
                if if_grant_id is None:
                    row = await conn.fetchrow(_INSERT, *values)
                else:
                    row = await conn.fetchrow(_REPLACE, *values, if_grant_id)
            except asyncpg.ForeignKeyViolationError:
                raise BotConnectorNotFound from None
            except asyncpg.UniqueViolationError:
                raise BotConnectorConflict from None
            if row is None:
                raise BotConnectorConflict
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
            return _grant(row)

    @tenant_query
    async def delete(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID, *, if_grant_id: UUID
    ) -> None:
        async with self._database.unit_of_work(ctx) as work:
            conn = work.connection_for(self._database, ctx)
            if (
                await conn.fetchval(_DELETE, ctx.user_id, bot_id, connector_id, if_grant_id)
                is not None
            ):
                await self._events.append(
                    ctx, grant_event(ctx, bot_id, connector_id, if_grant_id, "revoked"), uow=work
                )
                return
            if await conn.fetchrow(_GET, ctx.user_id, bot_id, connector_id) is None:
                raise BotConnectorNotFound
            raise BotConnectorConflict
