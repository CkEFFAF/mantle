"""Exclusive personal memory storage and atomic disclosure audit."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext

from . import sealed_json
from .database import Connection, Database, DatabaseUnitOfWork
from .events_protocol import EventActor, EventDraft, EventLog
from .memory_access_record import record_access
from .memory_audit import SensitiveCategory
from .protocol import Owner, UnitOfWork
from .registry import tenant_query

MAX_CONTENT: Final = 3000
type Decision = Literal["approved", "rejected", "approval_required"]
type PageCursor = tuple[datetime, UUID]

_LIST = """
    SELECT id, category, created_at FROM public.protected_memory_items
    WHERE owner_kind = 'user' AND owner_id = $1
      AND ($2::timestamptz IS NULL OR (created_at, id) < ($2, $3::uuid))
    ORDER BY created_at DESC, id DESC LIMIT $4
"""
_INSERT = """
    INSERT INTO public.protected_memory_items (owner_kind, owner_id, id, category, envelope, created_at)
    VALUES ('user', $1, $2, $3, $4, $5)
    RETURNING id, category, created_at
"""
_METADATA = """
    SELECT id, category, created_at FROM public.protected_memory_items
    WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
"""
_CONTENT = """
    SELECT id, category, created_at, envelope FROM public.protected_memory_items
    WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
"""
_DELETE = """
    DELETE FROM public.protected_memory_items WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
    RETURNING id, category, created_at
"""
_LOCK = """
    SELECT pg_advisory_xact_lock(hashtextextended('protected-memory:' || $1::text || ':' || $2::text, 0))
"""


@dataclass(frozen=True, slots=True)
class ProtectedMemory:
    id: UUID
    category: SensitiveCategory
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ProtectedAccess:
    memory: ProtectedMemory
    content: str | None = field(default=None, repr=False)


def validate_content(value: str) -> str:
    body = value.strip()
    if not 1 <= len(body) <= MAX_CONTENT:
        raise ValueError("Invalid protected memory length")
    try:
        body.encode("utf8")
    except UnicodeEncodeError:
        raise ValueError("Invalid protected memory encoding") from None
    return body


def _aad(owner: UUID, memory: UUID) -> bytes:
    return b"mantle.protected-memory.v1\0" + owner.bytes + memory.bytes


def _metadata(row: asyncpg.Record) -> ProtectedMemory:
    return ProtectedMemory(row["id"], row["category"], row["created_at"])


class PostgresProtectedMemory:
    def __init__(self, database: Database, events: EventLog, keys: KeyRing) -> None:
        self._database = database
        self._events = events
        self._keys = keys

    async def _audit(
        self,
        ctx: TenantContext,
        item: ProtectedMemory,
        event_type: str,
        request_id: UUID | None,
        work: DatabaseUnitOfWork,
        *,
        outcome: Decision | None = None,
    ) -> None:
        payload: JsonObject = {"memory_id": str(item.id), "category": item.category}
        if outcome is not None:
            payload.update(outcome=outcome, protected=True)
        event = await self._events.append(
            ctx,
            EventDraft(
                Owner.user(ctx.user_id),
                EventActor("user", ctx.user_id, "session"),
                event_type,
                payload,
                scope_id=f"user:{ctx.user_id}",
                request_id=request_id,
            ),
            uow=work,
        )
        await record_access(
            work.connection_for(self._database, ctx),
            ctx,
            event.ts,
            "reveal_sensitive"
            if outcome
            else "write"
            if event_type == "memory.protected_created"
            else "forget",
            (item.id,),
            scope=f"user:{ctx.user_id}",
            decision="ask"
            if outcome == "approval_required"
            else "deny"
            if outcome == "rejected"
            else "approved_once"
            if outcome == "approved"
            else "allow",
        )

    async def _lock(self, conn: Connection, ctx: TenantContext, memory_id: UUID) -> None:
        await conn.execute(_LOCK, str(ctx.user_id), str(memory_id))

    @tenant_query
    async def list(
        self, ctx: TenantContext, before: PageCursor | None, limit: int
    ) -> list[ProtectedMemory]:
        if not 1 <= limit <= 101:
            raise ValueError("Invalid protected memory page size")
        at, memory_id = before if before is not None else (None, None)
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, ctx.user_id, at, memory_id, limit)
        return [_metadata(row) for row in rows]

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        category: SensitiveCategory,
        content: str,
        now: datetime,
        request_id: UUID | None,
        *,
        work: UnitOfWork | None = None,
    ) -> ProtectedMemory:
        envelope = sealed_json.seal(
            self._keys, {"content": validate_content(content)}, _aad(ctx.user_id, memory_id), 20000
        )
        if envelope is None:
            raise ValueError("Protected memory is too large to seal")
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_INSERT, ctx.user_id, memory_id, category, envelope, now)
            if row is None:
                raise RuntimeError("Protected memory could not be saved")
            item = _metadata(row)
            await self._audit(ctx, item, "memory.protected_created", request_id, unit)
        return item

    @tenant_query
    async def access(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        outcome: Decision,
        request_id: UUID | None,
    ) -> ProtectedAccess | None:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            await self._lock(conn, ctx, memory_id)
            disclose = outcome == "approved"
            row = await conn.fetchrow(_CONTENT if disclose else _METADATA, ctx.user_id, memory_id)
            if row is None:
                return None
            item = _metadata(row)
            content = None
            if disclose:
                envelope = sealed_json.unseal(
                    self._keys, row["envelope"], _aad(ctx.user_id, memory_id)
                )
                opened = envelope.get("content")
                if not isinstance(opened, str):
                    raise sealed_json.Unavailable
                content = opened
            await self._audit(ctx, item, "memory.access_checked", request_id, unit, outcome=outcome)
        return ProtectedAccess(item, content)

    @tenant_query
    async def forget(self, ctx: TenantContext, memory_id: UUID, request_id: UUID | None) -> bool:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            await self._lock(conn, ctx, memory_id)
            row = await conn.fetchrow(_DELETE, ctx.user_id, memory_id)
            if row is None:
                return False
            await self._audit(ctx, _metadata(row), "memory.protected_forgotten", request_id, unit)
        return True
