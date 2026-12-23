"""PostgreSQL tenant event log and internal outbox cursor repository."""

from collections.abc import AsyncIterator, Mapping, Set
from contextlib import asynccontextmanager
from datetime import UTC
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .database import Connection, Database, DatabaseUnitOfWork
from .event_types import validate_event_payload
from .events_protocol import (
    AccountEventType,
    Event,
    EventActor,
    EventDraft,
    EventPosition,
    OutboxEvent,
    StreamEvent,
    account_event,
    require_event_owner,
    validate_consumer,
    validate_event_id,
    validate_page,
)
from .protocol import InvalidUnitOfWork, Owner, UnitOfWork, require_tenant
from .registry import tenant_query


def _event(row: asyncpg.Record) -> Event:
    actor = row["actor"]
    return Event(
        id=row["id"],
        ts=row["ts"],
        owner=Owner(row["owner_kind"], row["owner_id"]),
        actor=EventActor(actor["kind"], UUID(actor["id"]) if actor["id"] else None, actor["via"]),
        type=row["type"],
        payload=row["payload"],
        scope_id=row["scope_id"],
        request_id=row["request_id"],
        trust=row["trust"],
        provenance=row["provenance"],
    )


class PostgresEventLog:
    def __init__(self, database: Database, clock: Clock) -> None:
        self._database = database
        self._clock = clock

    @property
    def clock(self) -> Clock:
        return self._clock

    @asynccontextmanager
    async def _connection(
        self, ctx: TenantContext, uow: UnitOfWork | None
    ) -> AsyncIterator[Connection]:
        if uow is None:
            async with self._database.tenant_transaction(ctx) as connection:
                yield connection
            return
        if not isinstance(uow, DatabaseUnitOfWork):
            raise InvalidUnitOfWork("The event log requires a PostgreSQL unit of work")
        yield uow.connection_for(self._database, ctx)

    @tenant_query
    async def append(
        self, ctx: TenantContext | None, event: EventDraft, *, uow: UnitOfWork | None = None
    ) -> Event:
        tenant = require_tenant(ctx)
        require_event_owner(tenant, event.owner)
        async with self._connection(tenant, uow) as connection:
            return await self._insert(connection, event)

    async def _append_account_event(
        self,
        work: DatabaseUnitOfWork,
        user_id: UUID,
        event_type: AccountEventType,
        metadata: Mapping[str, JsonValue] | None = None,
    ) -> Event:
        """Write an identity audit event for a row just changed by the auth store."""
        connection = work.connection_for(self._database, None)
        event = account_event(user_id, event_type, metadata)
        # This temporary identity is confined to one audit append on the same connection.
        async with connection.transaction():
            bound = await connection.fetchval(
                """
                SELECT pg_catalog.set_config('mantle.user_id', $1, true)
                WHERE NULLIF(pg_catalog.current_setting('mantle.user_id', true), '') IS NULL
                """,
                str(user_id),
            )
            if bound is None:
                raise InvalidUnitOfWork("Account audit needs an unscoped transaction")
            appended = await self._insert(connection, event)
            await connection.fetchval("SELECT pg_catalog.set_config('mantle.user_id', '', true)")
            return appended

    async def _insert(self, connection: Connection, event: EventDraft) -> Event:
        payload = validate_event_payload(event.type, event.payload)
        trust, provenance = event.source()
        actor = {
            "kind": event.actor.kind,
            "id": str(event.actor.id) if event.actor.id is not None else None,
            "via": event.actor.via,
        }
        row = await connection.fetchrow(
            """
            INSERT INTO public.events
                (ts, owner_kind, owner_id, scope_id, actor, type, payload, trust, request_id,
                 provenance)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            RETURNING id, ts, owner_kind, owner_id, scope_id, actor, type, payload,
                      trust, request_id, provenance
            """,
            self._clock.now().astimezone(UTC),
            event.owner.kind,
            event.owner.id,
            event.scope_id,
            actor,
            event.type,
            payload,
            trust,
            event.request_id,
            provenance,
        )
        if row is None:
            raise RuntimeError("Event insertion returned no row")
        return _event(row)

    @tenant_query
    async def list(
        self,
        ctx: TenantContext | None,
        *,
        scope_id: str | None = None,
        types: Set[str] | None = None,
        after: int | None = None,
        limit: int = 50,
        uow: UnitOfWork | None = None,
    ) -> list[Event]:
        tenant = require_tenant(ctx)
        validate_page(after, limit)
        async with self._connection(tenant, uow) as connection:
            rows = await connection.fetch(
                """
                SELECT id, ts, owner_kind, owner_id, scope_id, actor, type, payload,
                       trust, request_id, provenance
                FROM public.events
                WHERE ($1::text IS NULL OR scope_id = $1)
                  AND ($2::text[] IS NULL OR type = ANY($2))
                  AND ($3::bigint IS NULL OR id > $3)
                ORDER BY id
                LIMIT $4
                """,
                scope_id,
                sorted(types) if types is not None else None,
                after,
                limit,
            )
        return [_event(row) for row in rows]


class PostgresOutbox:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def cursor(self, consumer: str) -> int:
        validate_consumer(consumer)
        async with self._database.unscoped_transaction() as connection:
            return int(await connection.fetchval("SELECT admin.cursor($1)", consumer))

    async def advance_cursor(self, consumer: str, event_id: int) -> int:
        validate_consumer(consumer)
        validate_event_id(event_id)
        async with self._database.unscoped_transaction() as connection:
            return int(
                await connection.fetchval("SELECT admin.advance_cursor($1, $2)", consumer, event_id)
            )

    async def events_after(self, after: int, limit: int = 50) -> list[OutboxEvent]:
        validate_page(after, limit)
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch("SELECT * FROM admin.events_after($1, $2)", after, limit)
        return [
            OutboxEvent(
                row["id"], Owner(row["owner_kind"], row["owner_id"]), row["scope_id"], row["type"]
            )
            for row in rows
        ]

    async def watermark(self) -> EventPosition:
        async with self._database.unscoped_transaction() as connection:
            xid = await connection.fetchval(_WATERMARK)
        return EventPosition(int(xid), 0)

    async def events_since(self, position: EventPosition, limit: int = 200) -> list[StreamEvent]:
        if not 1 <= limit <= 500:
            raise ValueError("Invalid event batch")
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(_SINCE, str(position.xid), position.id, limit)
        return [StreamEvent(EventPosition(int(row["xid"]), row["id"]), _event(row)) for row in rows]


_WATERMARK = "SELECT admin.event_watermark()::text"
_SINCE = """
    SELECT xid::text AS xid, id, ts, owner_kind, owner_id, scope_id, type, actor, payload,
           trust, request_id, provenance
    FROM admin.events_since($1::text::xid8, $2, $3)
"""
