"""PostgreSQL references and pins under the tenant policies."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource

from .actions import record_action
from .actions_protocol import ActionConflict
from .database import Connection, Database
from .events import PostgresEventLog
from .protocol import Owner, OwnerKind, UnitOfWork
from .refs_protocol import (
    MAX_PINS,
    InvalidRef,
    Pin,
    Ref,
    RefDraft,
    RefForbidden,
    RefKind,
    RefNotFound,
    ref_event,
)
from .registry import tenant_query
from .scopes_protocol import can_write

_SCOPE = "SELECT owner_kind, owner_id FROM public.scopes WHERE id = $1"
_INSERT = """
    INSERT INTO public.refs
      (id, owner_kind, owner_id, scope_id, kind, target_id, snapshot, created_by, created_at)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
    RETURNING id, owner_kind, owner_id, scope_id, kind, target_id, snapshot, created_by,
      created_at
"""
_GET = """
    SELECT id, owner_kind, owner_id, scope_id, kind, target_id, snapshot, created_by, created_at
    FROM public.refs WHERE id = $1
"""
_GET_MANY = """
    SELECT id, owner_kind, owner_id, scope_id, kind, target_id, snapshot, created_by, created_at
    FROM public.refs WHERE id = ANY($1::uuid[]) ORDER BY id
"""
_BACKLINKS = """
    SELECT id, owner_kind, owner_id, scope_id, kind, target_id, snapshot, created_by, created_at
    FROM public.refs WHERE kind = $1 AND target_id = $2
    ORDER BY created_at DESC, id DESC LIMIT $3
"""
_PIN = """
    INSERT INTO public.pins
      (owner_kind, owner_id, scope_id, ref_id, position, pinned_by, created_at)
    VALUES ($1, $2, $3, $4, $5, $6, $7)
    ON CONFLICT (owner_id, scope_id, ref_id) DO UPDATE SET position = EXCLUDED.position
    RETURNING position, pinned_by, created_at
"""
_UNPIN = """DELETE FROM public.pins WHERE scope_id=$1 AND ref_id=$2
    RETURNING position,pinned_by,created_at"""
_REVISION = """
    INSERT INTO public.pin_revisions(owner_kind,owner_id,scope_id,ref_id,version)
    VALUES ($1,$2,$3,$4,1)
    ON CONFLICT (owner_id,scope_id,ref_id) DO UPDATE SET version=pin_revisions.version+1
    RETURNING version
"""
_PINS = """
    SELECT r.id, r.owner_kind, r.owner_id, r.scope_id, r.kind, r.target_id, r.snapshot,
      r.created_by, r.created_at, p.position, p.pinned_by, p.created_at AS pinned_at
    FROM public.pins AS p
    JOIN public.refs AS r ON r.id = p.ref_id AND r.owner_id = p.owner_id
    WHERE p.scope_id = $1
    ORDER BY p.position, p.created_at, r.id
"""


def _ref(row: asyncpg.Record) -> Ref:
    snapshot = row["snapshot"]
    return Ref(
        id=row["id"],
        owner=Owner(cast(OwnerKind, row["owner_kind"]), row["owner_id"]),
        scope_id=row["scope_id"],
        kind=cast(RefKind, row["kind"]),
        target_id=row["target_id"],
        snapshot=cast(JsonObject, json.loads(snapshot) if isinstance(snapshot, str) else snapshot),
        created_by=row["created_by"],
        created_at=row["created_at"],
    )


async def _lock_pins(
    conn: Connection, owner: Owner, scope: str, ref: UUID, expected: int | None
) -> None:
    # Serialize capacity checks and compare revisions even for a previously removed pin.
    if not await conn.fetchval(
        "SELECT true FROM public.scopes WHERE owner_id=$1 AND id=$2 FOR NO KEY UPDATE",
        owner.id,
        scope,
    ):
        raise RefNotFound
    if expected is not None:
        version = await conn.fetchval(
            "SELECT version FROM public.pin_revisions WHERE owner_id=$1 AND scope_id=$2 AND ref_id=$3",
            owner.id,
            scope,
            ref,
        )
        if version != expected:
            raise ActionConflict(expected, version)


def _pin_snapshot(position: int, user: UUID, at: datetime) -> JsonObject:
    return {"position": position, "pinned_by": str(user), "created_at": at.isoformat()}


class PostgresRefStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @staticmethod
    async def _writable_scope(conn: Connection, ctx: TenantContext, scope_id: str) -> Owner:
        row = await conn.fetchrow(_SCOPE, scope_id)
        if row is None:
            raise RefNotFound
        owner = Owner(cast(OwnerKind, row["owner_kind"]), row["owner_id"])
        if not can_write(ctx, owner):
            raise RefForbidden
        return owner

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        draft: RefDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Ref:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            owner = await self._writable_scope(conn, ctx, draft.scope_id)
            row = await conn.fetchrow(
                _INSERT,
                draft.id,
                owner.kind,
                owner.id,
                draft.scope_id,
                draft.kind,
                draft.target_id,
                draft.snapshot,
                ctx.user_id,
                now,
            )
            assert row is not None
            ref = _ref(row)
            await self._events.append(ctx, ref_event(ctx, ref, "ref.created", source), uow=unit)
            return ref

    @tenant_query
    async def get(self, ctx: TenantContext, ref_id: UUID) -> Ref | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ref_id)
        return None if row is None else _ref(row)

    @tenant_query
    async def get_many(self, ctx: TenantContext, ref_ids: tuple[UUID, ...]) -> list[Ref]:
        if not 1 <= len(ref_ids) <= 100:
            raise InvalidRef
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_GET_MANY, list(ref_ids))
        return [_ref(row) for row in rows]

    @tenant_query
    async def backlinks(
        self, ctx: TenantContext, kind: RefKind, target_id: str, *, limit: int = 50
    ) -> list[Ref]:
        if not 1 <= limit <= 200:
            raise InvalidRef
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_BACKLINKS, kind, target_id, limit)
        return [_ref(row) for row in rows]

    @tenant_query
    async def pin(
        self,
        ctx: TenantContext,
        scope_id: str,
        ref_id: UUID,
        position: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
        expected: int | None = None,
        restore: tuple[UUID, datetime] | None = None,
    ) -> Pin:
        if not 0 <= position <= 999:
            raise InvalidRef
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            owner = await self._writable_scope(conn, ctx, scope_id)
            row = await conn.fetchrow(_GET, ref_id)
            if row is None or _ref(row).owner != owner:
                raise RefNotFound
            ref = _ref(row)
            await _lock_pins(conn, owner, scope_id, ref_id, expected)
            existing = {pin.ref.id: pin for pin in await self._pins(conn, scope_id)}
            old = existing.get(ref_id)
            if old is not None and old.position == position:
                return old
            if ref_id not in existing and len(existing) >= MAX_PINS:
                raise InvalidRef
            pinned = await conn.fetchrow(
                _PIN,
                owner.kind,
                owner.id,
                scope_id,
                ref_id,
                position,
                *(restore or (ctx.user_id, now)),
            )
            assert pinned is not None
            version = await conn.fetchval(_REVISION, owner.kind, owner.id, scope_id, ref_id)
            await record_action(
                self._database,
                conn,
                ctx,
                "ref.pin",
                ref_id,
                scope_id,
                now,
                owner=owner.id,
                before=version - 1,
                after=version,
                inverse={}
                if old is None
                else _pin_snapshot(old.position, old.pinned_by, old.created_at),
            )
            if ref_id not in existing:
                await self._events.append(ctx, ref_event(ctx, ref, "ref.pinned", source), uow=unit)
            return Pin(ref, pinned["position"], pinned["pinned_by"], pinned["created_at"])

    @tenant_query
    async def unpin(
        self,
        ctx: TenantContext,
        scope_id: str,
        ref_id: UUID,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
        expected: int | None = None,
    ) -> None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            owner = await self._writable_scope(conn, ctx, scope_id)
            await _lock_pins(conn, owner, scope_id, ref_id, expected)
            row = await conn.fetchrow(_GET, ref_id)
            removed = await conn.fetchrow(_UNPIN, scope_id, ref_id)
            if row is None or removed is None:
                raise RefNotFound
            version = await conn.fetchval(_REVISION, owner.kind, owner.id, scope_id, ref_id)
            event = await self._events.append(
                ctx, ref_event(ctx, _ref(row), "ref.unpinned", source), uow=unit
            )
            await record_action(
                self._database,
                conn,
                ctx,
                "ref.unpin",
                ref_id,
                scope_id,
                event.ts,
                owner=owner.id,
                before=version - 1,
                after=version,
                inverse=_pin_snapshot(
                    removed["position"], removed["pinned_by"], removed["created_at"]
                ),
            )

    @staticmethod
    async def _pins(conn: Connection, scope_id: str) -> list[Pin]:
        rows = await conn.fetch(_PINS, scope_id)
        return [Pin(_ref(row), row["position"], row["pinned_by"], row["pinned_at"]) for row in rows]

    @tenant_query
    async def pins(self, ctx: TenantContext, scope_id: str) -> list[Pin]:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_SCOPE, scope_id) is None:
                raise RefNotFound
            return await self._pins(conn, scope_id)
