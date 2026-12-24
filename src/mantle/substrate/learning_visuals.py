"""PostgreSQL visuals and lessons (0063). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .learning_protocol import LearningConflict, LearningNotFound
from .learning_visuals_protocol import Lesson, Visual, VisualStatus
from .protocol import UnitOfWork
from .registry import tenant_query

_V = "id,space_id,key,title,kind,spec,explanation,node_ids,origin,executor,status,reject_reason,version,created_at,replaces"
_V_LIST = (
    "SELECT "
    + _V
    + " FROM public.learn_visuals WHERE owner_id=$1 AND ($2::uuid IS NULL OR space_id=$2)"
    " AND ($3::text IS NULL OR status=$3) ORDER BY created_at, id LIMIT 500"
)
_V_GET = "SELECT " + _V + " FROM public.learn_visuals WHERE owner_id=$1 AND id=$2"
_V_NEW = (
    "INSERT INTO public.learn_visuals(owner_kind,owner_id,id,space_id,key,title,kind,spec,explanation,node_ids,origin,"
    "executor,status,reject_reason,created_at,updated_at,replaces)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$14,$15)"
    " RETURNING " + _V
)
_V_SET = (
    "UPDATE public.learn_visuals SET title=$3,kind=$4,spec=$5,explanation=$6,node_ids=$7,status=$8,reject_reason=$9,"
    "updated_at=$10,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$11 RETURNING " + _V
)
_V_TAKE = (
    "DELETE FROM public.learn_visuals WHERE owner_id=$1 AND id=$2 AND version=$3"
    " AND status='candidate' AND replaces IS NOT NULL RETURNING replaces"
)
_V_RENEW = (
    "UPDATE public.learn_visuals SET title=$3,kind=$4,spec=$5,explanation=$6,node_ids=$7,executor=$8,"
    "updated_at=$9,version=version+1 WHERE owner_id=$1 AND id=$2 AND status='approved' RETURNING "
    + _V
)
_V_VERSION = "SELECT version FROM public.learn_visuals WHERE owner_id=$1 AND id=$2"
_L = "id,section_id,title,beats,version"
_SECTION = "SELECT id FROM public.learn_sections WHERE owner_id=$1 AND id=$2"
_L_LIST = (
    "SELECT "
    + _L
    + " FROM public.learn_lessons WHERE owner_id=$1 AND section_id=$2 ORDER BY created_at, id LIMIT 50"
)
_L_NEW = (
    "INSERT INTO public.learn_lessons(owner_kind,owner_id,id,section_id,title,beats,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$6) RETURNING " + _L
)
_L_SET = (
    "UPDATE public.learn_lessons SET title=$3,beats=$4,updated_at=$5,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$6 RETURNING " + _L
)
_L_DEL = "DELETE FROM public.learn_lessons WHERE owner_id=$1 AND id=$2 RETURNING id"
_L_VERSION = "SELECT version FROM public.learn_lessons WHERE owner_id=$1 AND id=$2"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _visual(r: asyncpg.Record) -> Visual:
    return Visual(
        r["id"],
        r["space_id"],
        r["key"],
        r["title"],
        r["kind"],
        _json(r["spec"]) or {},
        _json(r["explanation"]) or {},
        tuple(r["node_ids"]),
        r["origin"],
        r["executor"],
        r["status"],
        r["reject_reason"],
        r["version"],
        r["created_at"],
        r["replaces"],
    )


def _lesson(r: asyncpg.Record) -> Lesson:
    return Lesson(
        r["id"], r["section_id"], r["title"], tuple(_json(r["beats"]) or ()), r["version"]
    )


class PostgresVisualStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def visuals(
        self,
        ctx: TenantContext,
        space_id: UUID | None = None,
        *,
        status: VisualStatus | None = None,
    ) -> list[Visual]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_visual(r) for r in await conn.fetch(_V_LIST, ctx.user_id, space_id, status)]

    @tenant_query
    async def get_visual(self, ctx: TenantContext, visual_id: UUID) -> Visual:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_V_GET, ctx.user_id, visual_id)
        if row is None:
            raise LearningNotFound
        return _visual(row)

    @tenant_query
    async def save_visual(
        self,
        ctx: TenantContext,
        visual: Visual,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Visual:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _V_NEW,
                        ctx.user_id,
                        visual.id,
                        visual.space_id,
                        visual.key,
                        visual.title,
                        visual.kind,
                        dict(visual.spec),
                        dict(visual.explanation),
                        list(visual.node_ids),
                        visual.origin,
                        visual.executor,
                        visual.status,
                        visual.reject_reason,
                        now,
                        visual.replaces,
                    )
                else:
                    row = await conn.fetchrow(
                        _V_SET,
                        ctx.user_id,
                        visual.id,
                        visual.title,
                        visual.kind,
                        dict(visual.spec),
                        dict(visual.explanation),
                        list(visual.node_ids),
                        visual.status,
                        visual.reject_reason,
                        now,
                        expected,
                    )
                    if row is None:
                        current = await conn.fetchval(_V_VERSION, ctx.user_id, visual.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _visual(row)

    @tenant_query
    async def replace_visual(
        self, ctx: TenantContext, candidate: Visual, now: datetime, *, expected: int
    ) -> Visual:
        async with self._db.tenant_transaction(ctx) as conn:
            target = await conn.fetchval(_V_TAKE, ctx.user_id, candidate.id, expected)
            if target is None:
                current = await conn.fetchval(_V_VERSION, ctx.user_id, candidate.id)
                raise LearningNotFound if current is None else LearningConflict(current)
            row = await conn.fetchrow(
                _V_RENEW,
                ctx.user_id,
                target,
                candidate.title,
                candidate.kind,
                dict(candidate.spec),
                dict(candidate.explanation),
                list(candidate.node_ids),
                candidate.executor,
                now,
            )
            if row is None:
                # The approved one is gone; rolling back keeps the candidate.
                raise LearningNotFound
        return _visual(row)

    @tenant_query
    async def lessons(self, ctx: TenantContext, section_id: UUID) -> list[Lesson]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_SECTION, ctx.user_id, section_id) is None:
                raise LearningNotFound
            return [_lesson(r) for r in await conn.fetch(_L_LIST, ctx.user_id, section_id)]

    @tenant_query
    async def save_lesson(
        self, ctx: TenantContext, lesson: Lesson, now: datetime, *, expected: int | None = None
    ) -> Lesson:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _L_NEW,
                        ctx.user_id,
                        lesson.id,
                        lesson.section_id,
                        lesson.title,
                        [list(b) if isinstance(b, (list, tuple)) else b for b in lesson.beats],
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _L_SET,
                        ctx.user_id,
                        lesson.id,
                        lesson.title,
                        [list(b) if isinstance(b, (list, tuple)) else b for b in lesson.beats],
                        now,
                        expected,
                    )
                    if row is None:
                        current = await conn.fetchval(_L_VERSION, ctx.user_id, lesson.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _lesson(row)

    @tenant_query
    async def delete_lesson(self, ctx: TenantContext, lesson_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_L_DEL, ctx.user_id, lesson_id) is None:
                raise LearningNotFound
