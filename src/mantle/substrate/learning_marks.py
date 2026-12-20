"""PostgreSQL annotations, edits and additions (0062). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .learning_marks_protocol import Addition, Annotation, Edit
from .learning_protocol import LearningConflict, LearningNotFound
from .registry import tenant_query

_A = "id,book_id,anchor,kind,color,body,ink,replies,section_revision,orphaned,version,created_at"
_A_BOOK = "SELECT id FROM public.learn_books WHERE owner_id=$1 AND id=$2"
_A_LIST = (
    "SELECT "
    + _A
    + " FROM public.learn_annotations WHERE owner_id=$1 AND book_id=$2 ORDER BY created_at, id LIMIT 2000"
)
_A_NEW = (
    "INSERT INTO public.learn_annotations(owner_kind,owner_id,id,book_id,anchor,kind,color,body,ink,replies,"
    "section_revision,orphaned,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$12)"
    " RETURNING " + _A
)
_A_SET = (
    "UPDATE public.learn_annotations SET anchor=$3,color=$4,body=$5,ink=$6,replies=$7,section_revision=$8,"
    "orphaned=$9,updated_at=$10,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$11 RETURNING "
    + _A
)
_A_VERSION = "SELECT version FROM public.learn_annotations WHERE owner_id=$1 AND id=$2"
_A_DEL = (
    "DELETE FROM public.learn_annotations WHERE owner_id=$1 AND id=$2"
    " AND ($3::int IS NULL OR version=$3) RETURNING id"
)
_ANCHOR_REVISION = (
    "SELECT s.revision FROM public.learn_sections s JOIN public.learn_chapters c"
    " ON c.owner_id=s.owner_id AND c.owner_kind=s.owner_kind AND c.id=s.chapter_id"
    " WHERE s.owner_id=$1 AND s.id=$2 AND c.book_id=$3 FOR SHARE OF s"
)
_E = "id,section_id,block_idx,original,edited,source,instruction,reason,auto,state,decided_at,created_at"
_SECTION = "SELECT id FROM public.learn_sections WHERE owner_id=$1 AND id=$2"
_E_LIST = (
    "SELECT "
    + _E
    + " FROM public.learn_edits WHERE owner_id=$1 AND section_id=$2 ORDER BY created_at, id LIMIT 500"
)
_E_GET = "SELECT " + _E + " FROM public.learn_edits WHERE owner_id=$1 AND id=$2"
_E_SET = (
    "INSERT INTO public.learn_edits(owner_kind,owner_id,id,section_id,block_idx,original,edited,source,instruction,"
    "reason,auto,state,decided_at,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)"
    " ON CONFLICT (owner_id,owner_kind,id) DO UPDATE SET edited=EXCLUDED.edited,state=EXCLUDED.state,"
    "decided_at=EXCLUDED.decided_at,reason=EXCLUDED.reason RETURNING " + _E
)
_D = "id,section_id,after_block_idx,text,state,created_at"
_D_LIST = (
    "SELECT "
    + _D
    + " FROM public.learn_additions WHERE owner_id=$1 AND section_id=$2 ORDER BY created_at, id LIMIT 500"
)
_D_SET = (
    "INSERT INTO public.learn_additions(owner_kind,owner_id,id,section_id,after_block_idx,text,state,created_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7) ON CONFLICT (owner_id,owner_kind,id) DO UPDATE SET"
    " text=EXCLUDED.text,state=EXCLUDED.state,after_block_idx=EXCLUDED.after_block_idx RETURNING "
    + _D
)
_D_DEL = "DELETE FROM public.learn_additions WHERE owner_id=$1 AND id=$2 RETURNING id"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _annotation(r: asyncpg.Record) -> Annotation:
    return Annotation(
        r["id"],
        r["book_id"],
        _json(r["anchor"]) or {},
        r["kind"],
        r["color"],
        r["body"],
        tuple(_json(r["ink"]) or ()),
        tuple(_json(r["replies"]) or ()),
        r["section_revision"],
        r["orphaned"],
        r["version"],
        r["created_at"],
    )


def _edit(r: asyncpg.Record) -> Edit:
    return Edit(
        r["id"],
        r["section_id"],
        r["block_idx"],
        _json(r["original"]) or {},
        r["edited"],
        r["source"],
        r["instruction"],
        r["reason"],
        r["auto"],
        r["state"],
        r["decided_at"],
        r["created_at"],
    )


def _addition(r: asyncpg.Record) -> Addition:
    return Addition(
        r["id"], r["section_id"], r["after_block_idx"], r["text"], r["state"], r["created_at"]
    )


class PostgresMarkStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def annotations(self, ctx: TenantContext, book_id: UUID) -> list[Annotation]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_A_BOOK, ctx.user_id, book_id) is None:
                raise LearningNotFound
            return [_annotation(r) for r in await conn.fetch(_A_LIST, ctx.user_id, book_id)]

    @tenant_query
    async def save_annotation(
        self, ctx: TenantContext, item: Annotation, now: datetime, *, expected: int | None = None
    ) -> Annotation:
        values = (
            dict(item.anchor),
            item.color,
            item.body,
            [dict(i) for i in item.ink],
            [dict(r) for r in item.replies],
            item.section_revision,
            item.orphaned,
        )
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    # Hold the revision stable through INSERT, including concurrent rewrites.
                    revision = await conn.fetchval(
                        _ANCHOR_REVISION, ctx.user_id, item.section_id(), item.book_id
                    )
                    if revision is None:
                        raise LearningNotFound
                    if revision != item.section_revision:
                        raise LearningConflict(revision)
                    row = await conn.fetchrow(
                        _A_NEW,
                        ctx.user_id,
                        item.id,
                        item.book_id,
                        values[0],
                        item.kind,
                        *values[1:],
                        now,
                    )
                else:
                    row = await conn.fetchrow(_A_SET, ctx.user_id, item.id, *values, now, expected)
                    if row is None:
                        current = await conn.fetchval(_A_VERSION, ctx.user_id, item.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _annotation(row)

    @tenant_query
    async def delete_annotation(
        self, ctx: TenantContext, annotation_id: UUID, *, expected: int | None = None
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_A_DEL, ctx.user_id, annotation_id, expected) is None:
                current = await conn.fetchval(_A_VERSION, ctx.user_id, annotation_id)
                raise LearningNotFound if current is None else LearningConflict(current)

    @tenant_query
    async def edits(self, ctx: TenantContext, section_id: UUID) -> list[Edit]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_SECTION, ctx.user_id, section_id) is None:
                raise LearningNotFound
            return [_edit(r) for r in await conn.fetch(_E_LIST, ctx.user_id, section_id)]

    @tenant_query
    async def get_edit(self, ctx: TenantContext, edit_id: UUID) -> Edit:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_E_GET, ctx.user_id, edit_id)
        if row is None:
            raise LearningNotFound
        return _edit(row)

    @tenant_query
    async def save_edit(self, ctx: TenantContext, item: Edit, now: datetime) -> Edit:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _E_SET,
                    ctx.user_id,
                    item.id,
                    item.section_id,
                    item.block_idx,
                    dict(item.original),
                    item.edited,
                    item.source,
                    item.instruction,
                    item.reason,
                    item.auto,
                    item.state,
                    item.decided_at,
                    item.created_at or now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _edit(row)

    @tenant_query
    async def additions(self, ctx: TenantContext, section_id: UUID) -> list[Addition]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_SECTION, ctx.user_id, section_id) is None:
                raise LearningNotFound
            return [_addition(r) for r in await conn.fetch(_D_LIST, ctx.user_id, section_id)]

    @tenant_query
    async def save_addition(self, ctx: TenantContext, item: Addition, now: datetime) -> Addition:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _D_SET,
                    ctx.user_id,
                    item.id,
                    item.section_id,
                    item.after_block_idx,
                    item.text,
                    item.state,
                    item.created_at or now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _addition(row)

    @tenant_query
    async def delete_addition(self, ctx: TenantContext, addition_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_D_DEL, ctx.user_id, addition_id) is None:
                raise LearningNotFound
