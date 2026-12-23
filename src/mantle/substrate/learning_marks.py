"""PostgreSQL annotations, edits and additions (0062). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .learning_content import _NOTE_NEW, _REVISION_NEW, _SECTION_GET, _section
from .learning_content_protocol import Note, Section
from .learning_marks_protocol import (
    CHANGE_LIMIT,
    Addition,
    Annotation,
    Edit,
    SectionChanges,
    draft_addition,
    filed_addition,
    review_edit,
)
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
_SECTION = "SELECT id FROM public.learn_sections WHERE owner_id=$1 AND id=$2"
# Same lock as save_section/finalize: serialize all body and decision writes per
# chapter. Fetch section and decision in fresh statements after taking the lock.
_CHANGE_LOCK = (
    "SELECT c.status,b.space_id FROM public.learn_chapters c"
    " JOIN public.learn_sections s ON s.owner_id=c.owner_id AND s.owner_kind=c.owner_kind AND s.chapter_id=c.id"
    " JOIN public.learn_books b ON b.owner_id=c.owner_id AND b.owner_kind=c.owner_kind AND b.id=c.book_id"
    " WHERE c.owner_id=$1 AND s.id=$2 FOR NO KEY UPDATE OF c"
)
_CHANGE_WRITE = (
    "UPDATE public.learn_sections SET blocks=$3,revision=revision+1,version=version+1,"
    "review='pending',feedback='',read_at=NULL,updated_at=$4"
    " WHERE owner_id=$1 AND id=$2 AND revision=$5 AND version=$6 RETURNING revision"
)
_READ_CHAPTER = "SELECT id FROM public.learn_chapters WHERE owner_id=$1 AND id=$2 FOR SHARE"
_CHANGES = (
    "SELECT id,revision FROM public.learn_sections WHERE owner_id=$1 AND chapter_id=$2 ORDER BY idx"
)
_E = "id,section_id,block_idx,original,edited,source,instruction,reason,auto,state,decided_at,created_at,section_revision"
_E_LIST = (
    "SELECT " + _E + " FROM public.learn_edits WHERE owner_id=$1 AND section_id=$2"
    " ORDER BY (state='pending') DESC,created_at DESC,id DESC LIMIT 500"
)
_E_GET = "SELECT " + _E + " FROM public.learn_edits WHERE owner_id=$1 AND id=$2"
_E_COUNT = "SELECT count(*) FROM public.learn_edits WHERE owner_id=$1 AND section_id=$2 AND state='pending'"
_E_NEW = (
    "INSERT INTO public.learn_edits(owner_kind,owner_id,id,section_id,block_idx,original,edited,source,instruction,"
    "reason,auto,created_at,section_revision,state) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'pending')"
)
_E_SET = (
    "UPDATE public.learn_edits SET state=$3,decided_at=$4,section_revision=$5"
    " WHERE owner_id=$1 AND id=$2 AND state=$6 RETURNING id"
)
_E_RECENT = (
    "SELECT picked.* FROM public.learn_sections s CROSS JOIN LATERAL ("
    "SELECT "
    + _E
    + " FROM public.learn_edits e WHERE e.owner_id=s.owner_id AND e.owner_kind=s.owner_kind"
    " AND e.section_id=s.id ORDER BY (e.state='pending') DESC,"
    " (e.state='kept' AND e.section_revision=s.revision) DESC NULLS LAST,"
    " e.created_at DESC,e.id DESC LIMIT $3) picked"
    " WHERE s.owner_id=$1 AND s.chapter_id=$2"
    " ORDER BY s.idx,picked.created_at DESC,picked.id DESC"
)
_D = "id,section_id,after_block_idx,text,state,created_at,section_revision,note_id"
_D_LIST = (
    "SELECT " + _D + " FROM public.learn_additions WHERE owner_id=$1 AND section_id=$2"
    " ORDER BY (state='draft') DESC,created_at DESC,id DESC LIMIT 500"
)
_D_RECENT = (
    "SELECT picked.* FROM public.learn_sections s CROSS JOIN LATERAL ("
    "SELECT "
    + _D
    + " FROM public.learn_additions a WHERE a.owner_id=s.owner_id AND a.owner_kind=s.owner_kind"
    " AND a.section_id=s.id ORDER BY (a.state='draft') DESC,a.created_at DESC,a.id DESC LIMIT $3) picked"
    " WHERE s.owner_id=$1 AND s.chapter_id=$2 ORDER BY s.idx,picked.created_at DESC,picked.id DESC"
)
_D_COUNT = "SELECT count(*) FROM public.learn_additions WHERE owner_id=$1 AND section_id=$2 AND state='draft'"
_D_NEW = (
    "INSERT INTO public.learn_additions(owner_kind,owner_id,id,section_id,after_block_idx,text,created_at,section_revision,state)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,'draft')"
)
_D_GET = "SELECT " + _D + " FROM public.learn_additions WHERE owner_id=$1 AND id=$2 FOR UPDATE"
_D_SET = (
    "UPDATE public.learn_additions SET state=$3,note_id=$4,section_revision=$5"
    " WHERE owner_id=$1 AND id=$2 AND state='draft' RETURNING id"
)
_D_DEL = (
    "DELETE FROM public.learn_additions WHERE owner_id=$1 AND id=$2 AND state='draft' RETURNING id"
)


async def _locked(conn: Connection, owner: UUID, section_id: UUID) -> tuple[Section, bool, UUID]:
    lock = await conn.fetchrow(_CHANGE_LOCK, owner, section_id)
    if lock is None:
        raise LearningNotFound
    row = await conn.fetchrow(_SECTION_GET, owner, section_id)
    if row is None:
        raise LearningNotFound
    return _section(row), lock["status"] == "final", lock["space_id"]


async def _write(
    conn: Connection, owner: UUID, section: Section, source: str, now: datetime
) -> None:
    blocks = list(section.blocks)
    revision = await conn.fetchval(
        _CHANGE_WRITE, owner, section.id, blocks, now, section.revision, section.version
    )
    if revision is None:
        raise LearningConflict(section.revision)
    await conn.execute(_REVISION_NEW, owner, section.id, revision, blocks, source, now)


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
        r["section_revision"],
    )


def _addition(r: asyncpg.Record) -> Addition:
    return Addition(
        r["id"],
        r["section_id"],
        r["after_block_idx"],
        r["text"],
        r["state"],
        r["created_at"],
        section_revision=r["section_revision"],
        note_id=r["note_id"],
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
    async def save_edit(
        self, ctx: TenantContext, item: Edit, now: datetime, *, expected_revision: int | None = None
    ) -> Edit:
        owner = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            section, final, _ = await _locked(conn, owner, item.section_id)
            row = await conn.fetchrow(_E_GET, owner, item.id)
            old = _edit(row) if row else None
            current, updated = review_edit(section, final, item, old, now, expected_revision)
            if old is None:
                if await conn.fetchval(_E_COUNT, owner, section.id) >= CHANGE_LIMIT - 1:
                    raise LearningConflict(section.revision)
                try:
                    await conn.execute(
                        _E_NEW,
                        owner,
                        current.id,
                        section.id,
                        current.block_idx,
                        current.original,
                        current.edited,
                        current.source,
                        current.instruction,
                        current.reason,
                        current.auto,
                        now,
                        current.section_revision,
                    )
                except asyncpg.UniqueViolationError:
                    raise LearningConflict(section.revision) from None
            else:
                if updated is not None:
                    source = "edit" if current.state == "kept" else "revert"
                    await _write(conn, owner, updated, f"{source}:{current.id}", now)
                if (
                    await conn.fetchval(
                        _E_SET,
                        owner,
                        current.id,
                        current.state,
                        now,
                        current.section_revision,
                        old.state,
                    )
                    is None
                ):
                    raise LearningConflict(section.revision)
            return current

    @tenant_query
    async def additions(self, ctx: TenantContext, section_id: UUID) -> list[Addition]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_SECTION, ctx.user_id, section_id) is None:
                raise LearningNotFound
            return [_addition(r) for r in await conn.fetch(_D_LIST, ctx.user_id, section_id)]

    @tenant_query
    async def save_addition(self, ctx: TenantContext, item: Addition, now: datetime) -> Addition:
        owner = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            section, _, _ = await _locked(conn, owner, item.section_id)
            draft = draft_addition(section, item, now)
            if await conn.fetchval(_D_COUNT, owner, section.id) >= CHANGE_LIMIT:
                raise LearningConflict(section.revision)
            try:
                await conn.execute(
                    _D_NEW,
                    owner,
                    draft.id,
                    section.id,
                    draft.after_block_idx,
                    draft.text,
                    now,
                    section.revision,
                )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(section.revision) from None
            return draft

    @tenant_query
    async def file_addition(
        self,
        ctx: TenantContext,
        section_id: UUID,
        addition_id: UUID,
        now: datetime,
        *,
        expected_revision: int,
        note_id: UUID | None,
    ) -> Addition:
        owner = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            section, final, space_id = await _locked(conn, owner, section_id)
            row = await conn.fetchrow(_D_GET, owner, addition_id)
            if row is None:
                raise LearningNotFound
            saved, target = filed_addition(
                section, final, _addition(row), expected_revision, space_id, note_id
            )
            if isinstance(target, Note):
                try:
                    await conn.execute(
                        _NOTE_NEW,
                        owner,
                        target.id,
                        target.space_id,
                        target.title,
                        target.body,
                        target.origin,
                        False,
                        now,
                    )
                except asyncpg.UniqueViolationError:
                    raise LearningConflict(section.revision) from None
            else:
                await _write(conn, owner, target, f"addition:{addition_id}", now)
            if (
                await conn.fetchval(
                    _D_SET, owner, saved.id, saved.state, saved.note_id, saved.section_revision
                )
                is None
            ):
                raise LearningConflict(section.revision)
            return saved

    @tenant_query
    async def delete_addition(self, ctx: TenantContext, addition_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_D_DEL, ctx.user_id, addition_id) is None:
                if await conn.fetchrow(_D_GET, ctx.user_id, addition_id) is None:
                    raise LearningNotFound
                raise LearningConflict(1)

    @tenant_query
    async def changes(self, ctx: TenantContext, chapter_id: UUID) -> list[SectionChanges]:
        owner = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_READ_CHAPTER, owner, chapter_id) is None:
                raise LearningNotFound
            sections = await conn.fetch(_CHANGES, owner, chapter_id)
            edits: dict[UUID, list[Edit]] = {}
            additions: dict[UUID, list[Addition]] = {}
            for row in await conn.fetch(_E_RECENT, owner, chapter_id, CHANGE_LIMIT):
                edits.setdefault(row["section_id"], []).append(_edit(row))
            for row in await conn.fetch(_D_RECENT, owner, chapter_id, CHANGE_LIMIT):
                additions.setdefault(row["section_id"], []).append(_addition(row))
            return [
                SectionChanges(
                    row["id"],
                    row["revision"],
                    tuple(edits.get(row["id"], ())),
                    tuple(additions.get(row["id"], ())),
                )
                for row in sections
            ]
