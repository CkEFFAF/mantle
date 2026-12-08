"""PostgreSQL tenant event log and internal outbox cursor repository."""

from collections.abc import AsyncIterator, Set
from contextlib import asynccontextmanager
from datetime import UTC
from uuid import UUID

import asyncpg

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .database import Connection, Database, DatabaseUnitOfWork
from .event_types import validate_event_payload
from .events_protocol import (
    Event,
    EventActor,
    EventDraft,
    OutboxEvent,
    require_event_owner,
    validate_consumer,
    validate_event_id,
    validate_page,
)
from .protocol import InvalidUnitOfWork, Owner, TenantUnitOfWork, require_tenant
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
    )


class PostgresEventLog:
    def __init__(self, database: Database, clock: Clock) -> None:
        self._database = database
        self._clock = clock

    @asynccontextmanager
    async def _connection(
        self, ctx: TenantContext, uow: TenantUnitOfWork | None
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
        self, ctx: TenantContext | None, event: EventDraft, *, uow: TenantUnitOfWork | None = None
    ) -> Event:
        tenant = require_tenant(ctx)
        require_event_owner(tenant, event.owner)
        payload = validate_event_payload(event.type, event.payload)
        actor = {
            "kind": event.actor.kind,
            "id": str(event.actor.id) if event.actor.id is not None else None,
            "via": event.actor.via,
        }
        async with self._connection(tenant, uow) as connection:
            row = await connection.fetchrow(
                """
                INSERT INTO public.events
                    (ts, owner_kind, owner_id, scope_id, actor, type, payload, trust, request_id)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING id, ts, owner_kind, owner_id, scope_id, actor, type, payload,
                          trust, request_id
                """,
                self._clock.now().astimezone(UTC),
                event.owner.kind,
                event.owner.id,
                event.scope_id,
                actor,
                event.type,
                payload,
                event.trust,
                event.request_id,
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
        uow: TenantUnitOfWork | None = None,
    ) -> list[Event]:
        tenant = require_tenant(ctx)
        validate_page(after, limit)
        async with self._connection(tenant, uow) as connection:
            rows = await connection.fetch(
                """
                SELECT id, ts, owner_kind, owner_id, scope_id, actor, type, payload,
                       trust, request_id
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
