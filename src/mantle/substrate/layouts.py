"""User-owned layout snapshots with atomic default switches."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .layouts_protocol import (
    Layout,
    LayoutConflict,
    LayoutDraft,
    LayoutExists,
    LayoutUnavailable,
    PanelTargets,
    validate_layout,
)
from .protocol import UnitOfWork
from .registry import tenant_query

_GET = """
    SELECT id,scope_id,name,tree,is_default,version,updated_at FROM public.layouts
    WHERE owner_id=$1 AND id=$2
"""
_LIST = """
    SELECT id,scope_id,name,tree,is_default,version,updated_at FROM public.layouts
    WHERE owner_id=$1 AND scope_id IS NOT DISTINCT FROM $2::text
        AND ($3::uuid IS NULL OR id > $3) ORDER BY id LIMIT $4
"""
_SCOPE = """
    SELECT id FROM public.scopes WHERE owner_id=$1 AND owner_kind='user' AND id=$2
        AND kind IN ('project','agent') AND status='active' FOR SHARE
"""
_CHATS = """
    SELECT id FROM public.conversations c
    WHERE c.owner_id=$1 AND c.id=ANY($2::uuid[]) AND c.archived_at IS NULL
      AND ($3::text IS NULL OR c.scope_id=$3 OR EXISTS (
        SELECT 1 FROM public.bots b WHERE b.owner_id=$1 AND b.scope_id=$3
          AND b.id=ANY(c.bot_ids)
      )) FOR SHARE
"""
_RECORDS = """
    SELECT id, type FROM public.records
    WHERE owner_kind='user' AND owner_id=$1 AND scope_id=$2 AND id=ANY($3::uuid[])
    FOR SHARE
"""
_DEVICES = """
    SELECT id FROM public.devices
    WHERE owner_kind='user' AND owner_id=$1 AND revoked_at IS NULL AND id=ANY($2::uuid[])
    FOR SHARE
"""
_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('layouts:' || $1::text, 0))"
_CLEAR = """
    UPDATE public.layouts SET is_default=false,version=version+1,updated_at=$4
    WHERE owner_id=$1 AND id<>$2 AND scope_id IS NOT DISTINCT FROM $3::text AND is_default
"""
_CREATE = """
    INSERT INTO public.layouts(owner_kind,owner_id,id,scope_id,name,name_key,tree,is_default,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8)
    RETURNING id,scope_id,name,tree,is_default,version,updated_at
"""
_UPDATE = """
    UPDATE public.layouts SET name=$4,name_key=$5,tree=$6,is_default=$7,updated_at=$8,version=version+1
    WHERE owner_id=$1 AND id=$2 AND scope_id IS NOT DISTINCT FROM $3::text
    RETURNING id,scope_id,name,tree,is_default,version,updated_at
"""
_DELETE = "DELETE FROM public.layouts WHERE owner_id=$1 AND id=$2"


async def _get(conn: Connection, user: UUID, key: UUID) -> Layout:
    row = await conn.fetchrow(_GET, user, key)
    if row is None:
        raise LayoutUnavailable
    return Layout(**dict(row))


async def _check_scope(conn: Connection, user: UUID, scope: str | None) -> None:
    if scope is not None and await conn.fetchval(_SCOPE, user, scope) is None:
        raise LayoutUnavailable


async def _check_targets(
    conn: Connection, user: UUID, scope_id: str | None, targets: PanelTargets
) -> None:
    if targets.chats and len(await conn.fetch(_CHATS, user, targets.chats, scope_id)) != len(
        targets.chats
    ):
        raise LayoutUnavailable
    if targets.devices and len(await conn.fetch(_DEVICES, user, targets.devices)) != len(
        targets.devices
    ):
        raise LayoutUnavailable
    if targets.records:
        rows = await conn.fetch(_RECORDS, user, scope_id or f"user:{user}", list(targets.records))
        notes = {row["id"] for row in rows if row["type"] == "note"}
        if len(rows) != len(targets.records) or not targets.documents <= notes:
            raise LayoutUnavailable


class PostgresLayoutStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def list_layouts(
        self,
        ctx: TenantContext,
        scope_id: str | None,
        *,
        after: UUID | None = None,
        limit: int = 50,
    ) -> list[Layout]:
        async with self._db.tenant_transaction(ctx) as conn:
            await _check_scope(conn, ctx.user_id, scope_id)
            rows = await conn.fetch(_LIST, ctx.user_id, scope_id, after, max(1, min(201, limit)))
        return [Layout(**dict(row)) for row in rows]

    @tenant_query
    async def get(self, ctx: TenantContext, layout_id: UUID) -> Layout:
        async with self._db.tenant_transaction(ctx) as conn:
            return await _get(conn, ctx.user_id, layout_id)

    @tenant_query
    async def save(
        self,
        ctx: TenantContext,
        layout_id: UUID,
        draft: LayoutDraft,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Layout:
        targets = validate_layout(draft)
        user = ctx.user_id
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.fetchval(_LOCK, str(user))
            if expected is not None:
                old = await _get(conn, user, layout_id)
                if old.version != expected or old.scope_id != draft.scope_id:
                    raise LayoutConflict
            await _check_scope(conn, user, draft.scope_id)
            await _check_targets(conn, user, draft.scope_id, targets)
            try:
                async with conn.transaction():
                    if draft.is_default:
                        await conn.execute(_CLEAR, user, layout_id, draft.scope_id, now)
                    row = await conn.fetchrow(
                        _CREATE if expected is None else _UPDATE,
                        user,
                        layout_id,
                        draft.scope_id,
                        draft.name,
                        draft.name.casefold(),
                        draft.tree,
                        draft.is_default,
                        now,
                    )
            except asyncpg.UniqueViolationError:
                raise LayoutExists from None
            assert row is not None
            return Layout(**dict(row))

    @tenant_query
    async def delete(
        self, ctx: TenantContext, layout_id: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.fetchval(_LOCK, str(ctx.user_id))
            if (await _get(conn, ctx.user_id, layout_id)).version != expected:
                raise LayoutConflict
            await conn.execute(_DELETE, ctx.user_id, layout_id)
