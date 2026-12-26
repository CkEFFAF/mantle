"""PostgreSQL learning content (0059). Every statement is fixed; values are parameters."""

import json
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .learning_content_protocol import (
    Book,
    BookStatus,
    Chapter,
    Note,
    Revision,
    Section,
    book_progress,
)
from .learning_protocol import LearningConflict, LearningNotFound
from .registry import tenant_query

_BOOK = 'id,space_id,title,goal,depth,"desc",status,version,created_at'
_BOOKS = (
    "SELECT " + _BOOK + " FROM public.learn_books WHERE owner_id=$1"
    " AND ($2::uuid IS NULL OR space_id=$2) ORDER BY created_at DESC, id DESC LIMIT 200"
)
_BOOK_GET = "SELECT " + _BOOK + " FROM public.learn_books WHERE owner_id=$1 AND id=$2"
_BOOK_LOCK = _BOOK_GET + " FOR NO KEY UPDATE"
_CHAPTER_STATUSES = (
    "SELECT DISTINCT status FROM public.learn_chapters WHERE owner_id=$1 AND book_id=$2"
)
_BOOK_PROGRESS = (
    "UPDATE public.learn_books SET status=$3,updated_at=$4,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND status <> 'archived' AND status <> $3"
)
_BOOK_NEW = (
    'INSERT INTO public.learn_books(owner_kind,owner_id,id,space_id,title,goal,depth,"desc",status,'
    "created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9) RETURNING " + _BOOK
)
_BOOK_SET = (
    'UPDATE public.learn_books SET title=$3,goal=$4,depth=$5,"desc"=$6,status=$7,updated_at=$8,'
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$9 RETURNING " + _BOOK
)
_BOOK_DEL = (
    "DELETE FROM public.learn_books WHERE owner_id=$1 AND id=$2 AND status='archived' RETURNING id"
)
_BOOK_VERSION = "SELECT version FROM public.learn_books WHERE owner_id=$1 AND id=$2"

_CHAPTER = "id,book_id,idx,title,node_ids,status,outline,read_minutes,finalized_snapshot,version"
_CHAPTERS = (
    "SELECT " + _CHAPTER + " FROM public.learn_chapters WHERE owner_id=$1 AND book_id=$2"
    " ORDER BY idx LIMIT 50"
)
_CHAPTER_GET = "SELECT " + _CHAPTER + " FROM public.learn_chapters WHERE owner_id=$1 AND id=$2"
_CHAPTER_LOCK = (
    "SELECT version,status FROM public.learn_chapters WHERE owner_id=$1 AND id=$2 FOR NO KEY UPDATE"
)
_SECTION_VERSIONS = (
    "SELECT id,version FROM public.learn_sections WHERE owner_id=$1 AND chapter_id=$2"
)
_CHAPTER_NEW = (
    "INSERT INTO public.learn_chapters(owner_kind,owner_id,id,book_id,idx,title,node_ids,status,"
    "outline,read_minutes,finalized_snapshot,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11) RETURNING " + _CHAPTER
)
_CHAPTER_SET = (
    "UPDATE public.learn_chapters SET title=$3,node_ids=$4,status=$5,outline=$6,read_minutes=$7,"
    "finalized_snapshot=$8,updated_at=$9,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$10 AND book_id=$11 RETURNING " + _CHAPTER
)
_CHAPTER_VERSION = "SELECT version FROM public.learn_chapters WHERE owner_id=$1 AND id=$2"

_SECTION = (
    "id,chapter_id,idx,title,blocks,authors,review,feedback,rewrites,revision,read_at,version"
)
_SECTIONS = (
    "SELECT " + _SECTION + " FROM public.learn_sections WHERE owner_id=$1 AND chapter_id=$2"
    " ORDER BY idx LIMIT 20"
)
_SECTION_GET = "SELECT " + _SECTION + " FROM public.learn_sections WHERE owner_id=$1 AND id=$2"
_SECTION_NEW = (
    "INSERT INTO public.learn_sections(owner_kind,owner_id,id,chapter_id,idx,title,blocks,authors,"
    "review,feedback,rewrites,revision,read_at,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,1,$11,$12,$12) RETURNING " + _SECTION
)
_SECTION_SET = (
    "UPDATE public.learn_sections SET title=$3,blocks=$4,authors=$5,review=$6,feedback=$7,"
    "rewrites=$8,read_at=$9,revision=revision + CASE WHEN blocks IS DISTINCT FROM $4 THEN 1 ELSE 0 END,"
    "updated_at=$10,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$11"
    " RETURNING " + _SECTION
)
_SECTION_VERSION = "SELECT version FROM public.learn_sections WHERE owner_id=$1 AND id=$2"
_REVISION_NEW = (
    "INSERT INTO public.learn_section_revisions(owner_kind,owner_id,section_id,revision,blocks,"
    "source,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6)"
)
_REVISIONS = (
    "SELECT revision,blocks,source,created_at FROM public.learn_section_revisions"
    " WHERE owner_id=$1 AND section_id=$2 ORDER BY revision DESC LIMIT 50"
)

_NOTE = "id,space_id,title,body,origin,public,version,created_at"
_NOTES = (
    "SELECT " + _NOTE + " FROM public.learn_notes WHERE owner_id=$1"
    " AND ($2::uuid IS NULL OR space_id=$2) ORDER BY created_at DESC, id DESC LIMIT 200"
)
_NOTE_GET = "SELECT " + _NOTE + " FROM public.learn_notes WHERE owner_id=$1 AND id=$2"
_NOTE_NEW = (
    "INSERT INTO public.learn_notes(owner_kind,owner_id,id,space_id,title,body,origin,public,"
    "created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$8) RETURNING " + _NOTE
)
_NOTE_SET = (
    "UPDATE public.learn_notes SET title=$3,body=$4,origin=$5,public=$6,updated_at=$7,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _NOTE
)
_NOTE_VERSION = "SELECT version FROM public.learn_notes WHERE owner_id=$1 AND id=$2"
_NOTE_DEL = (
    "DELETE FROM public.learn_notes WHERE owner_id=$1 AND id=$2"
    " AND ($3::int IS NULL OR version=$3) RETURNING id"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _book(r: asyncpg.Record) -> Book:
    return Book(
        r["id"],
        r["space_id"],
        r["title"],
        r["goal"],
        r["depth"],
        r["desc"],
        r["status"],
        r["version"],
        r["created_at"],
    )


def _chapter(r: asyncpg.Record) -> Chapter:
    return Chapter(
        r["id"],
        r["book_id"],
        r["idx"],
        r["title"],
        tuple(r["node_ids"]),
        r["status"],
        _json(r["outline"]) or {},
        r["read_minutes"],
        _json(r["finalized_snapshot"]),
        r["version"],
    )


def _section(r: asyncpg.Record) -> Section:
    return Section(
        r["id"],
        r["chapter_id"],
        r["idx"],
        r["title"],
        tuple(_json(r["blocks"]) or ()),
        tuple(_json(r["authors"]) or ()),
        r["review"],
        r["feedback"],
        r["rewrites"],
        r["revision"],
        r["read_at"],
        r["version"],
    )


def _note(r: asyncpg.Record) -> Note:
    return Note(
        r["id"],
        r["space_id"],
        r["title"],
        r["body"],
        r["origin"],
        r["public"],
        r["version"],
        r["created_at"],
    )


async def _conflict(conn: Connection, statement: str, owner: UUID, key: UUID) -> Exception:
    current = await conn.fetchval(statement, owner, key)
    return LearningNotFound() if current is None else LearningConflict(current)


async def _progress(conn: Connection, owner: UUID, book_id: UUID) -> BookStatus:
    rows = await conn.fetch(_CHAPTER_STATUSES, owner, book_id)
    return book_progress({r["status"] for r in rows})


class PostgresContentStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def books(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Book]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_book(r) for r in await conn.fetch(_BOOKS, ctx.user_id, space_id)]

    @tenant_query
    async def get_book(self, ctx: TenantContext, book_id: UUID) -> Book:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_BOOK_GET, ctx.user_id, book_id)
        if row is None:
            raise LearningNotFound
        return _book(row)

    @tenant_query
    async def save_book(
        self, ctx: TenantContext, book: Book, now: datetime, *, expected: int | None = None
    ) -> Book:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _BOOK_NEW,
                        ctx.user_id,
                        book.id,
                        book.space_id,
                        book.title,
                        book.goal,
                        book.depth,
                        book.desc,
                        book.status,
                        now,
                    )
                else:
                    if await conn.fetchrow(_BOOK_LOCK, ctx.user_id, book.id) is None:
                        raise LearningNotFound
                    status = (
                        "archived"
                        if book.status == "archived"
                        else await _progress(conn, ctx.user_id, book.id)
                    )
                    row = await conn.fetchrow(
                        _BOOK_SET,
                        ctx.user_id,
                        book.id,
                        book.title,
                        book.goal,
                        book.depth,
                        book.desc,
                        status,
                        now,
                        expected,
                    )
                    if row is None:
                        raise await _conflict(conn, _BOOK_VERSION, ctx.user_id, book.id)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _book(row)

    @tenant_query
    async def delete_book(self, ctx: TenantContext, book_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_BOOK_DEL, ctx.user_id, book_id) is None:
                raise await _conflict(conn, _BOOK_VERSION, ctx.user_id, book_id)

    @tenant_query
    async def chapters(self, ctx: TenantContext, book_id: UUID) -> list[Chapter]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_BOOK_GET, ctx.user_id, book_id) is None:
                raise LearningNotFound
            return [_chapter(r) for r in await conn.fetch(_CHAPTERS, ctx.user_id, book_id)]

    @tenant_query
    async def get_chapter(self, ctx: TenantContext, chapter_id: UUID) -> Chapter:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_CHAPTER_GET, ctx.user_id, chapter_id)
        if row is None:
            raise LearningNotFound
        return _chapter(row)

    @tenant_query
    async def save_chapter(
        self,
        ctx: TenantContext,
        chapter: Chapter,
        now: datetime,
        *,
        expected: int | None = None,
        expected_sections: dict[UUID, int] | None = None,
    ) -> Chapter:
        values = (
            chapter.title,
            list(chapter.node_ids),
            chapter.status,
            dict(chapter.outline),
            chapter.read_minutes,
            chapter.finalized_snapshot,
        )
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                # Serialize chapter transitions and archive changes for this book only.
                # Read the siblings in a fresh statement after acquiring the lock.
                book = await conn.fetchrow(_BOOK_LOCK, ctx.user_id, chapter.book_id)
                if book is None:
                    raise LearningNotFound
                if expected_sections is not None:
                    # Section writes take this same lock, including inserts. Checking only
                    # the existing section rows would miss an in-flight new section.
                    current = await conn.fetchrow(_CHAPTER_LOCK, ctx.user_id, chapter.id)
                    if current is None:
                        raise LearningNotFound
                    versions = await conn.fetch(_SECTION_VERSIONS, ctx.user_id, chapter.id)
                    if {r["id"]: r["version"] for r in versions} != expected_sections:
                        raise LearningConflict(current["version"])
                if expected is None:
                    row = await conn.fetchrow(
                        _CHAPTER_NEW,
                        ctx.user_id,
                        chapter.id,
                        chapter.book_id,
                        chapter.idx,
                        *values,
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _CHAPTER_SET,
                        ctx.user_id,
                        chapter.id,
                        *values,
                        now,
                        expected,
                        chapter.book_id,
                    )
                    if row is None:
                        raise await _conflict(conn, _CHAPTER_VERSION, ctx.user_id, chapter.id)
                if book["status"] != "archived":
                    status = await _progress(conn, ctx.user_id, chapter.book_id)
                    if status != book["status"]:
                        await conn.execute(
                            _BOOK_PROGRESS, ctx.user_id, chapter.book_id, status, now
                        )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _chapter(row)

    @tenant_query
    async def sections(self, ctx: TenantContext, chapter_id: UUID) -> list[Section]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_CHAPTER_GET, ctx.user_id, chapter_id) is None:
                raise LearningNotFound
            return [_section(r) for r in await conn.fetch(_SECTIONS, ctx.user_id, chapter_id)]

    @tenant_query
    async def get_section(self, ctx: TenantContext, section_id: UUID) -> Section:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SECTION_GET, ctx.user_id, section_id)
        if row is None:
            raise LearningNotFound
        return _section(row)

    @tenant_query
    async def save_section(
        self,
        ctx: TenantContext,
        section: Section,
        now: datetime,
        *,
        expected: int | None = None,
        source: str = "user",
    ) -> Section:
        blocks = [dict(b) for b in section.blocks]
        authors = [dict(a) for a in section.authors]
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                chapter = await conn.fetchrow(_CHAPTER_LOCK, ctx.user_id, section.chapter_id)
                if chapter is None:
                    raise LearningNotFound
                if expected is None:
                    if chapter["status"] == "final":
                        raise LearningConflict(chapter["version"])
                    row = await conn.fetchrow(
                        _SECTION_NEW,
                        ctx.user_id,
                        section.id,
                        section.chapter_id,
                        section.idx,
                        section.title,
                        blocks,
                        authors,
                        section.review,
                        section.feedback,
                        section.rewrites,
                        section.read_at,
                        now,
                    )
                    assert row is not None
                    await conn.execute(
                        _REVISION_NEW, ctx.user_id, section.id, 1, blocks, source[:80], now
                    )
                else:
                    before = await conn.fetchrow(_SECTION_GET, ctx.user_id, section.id)
                    if before is None:
                        raise LearningNotFound
                    if before["chapter_id"] != section.chapter_id:
                        raise LearningConflict(before["version"])
                    if chapter["status"] == "final" and (
                        section.read_at is None
                        or replace(_section(before), read_at=section.read_at) != section
                    ):
                        raise LearningConflict(before["version"])
                    row = await conn.fetchrow(
                        _SECTION_SET,
                        ctx.user_id,
                        section.id,
                        section.title,
                        blocks,
                        authors,
                        section.review,
                        section.feedback,
                        section.rewrites,
                        section.read_at,
                        now,
                        expected,
                    )
                    if row is None:
                        raise await _conflict(conn, _SECTION_VERSION, ctx.user_id, section.id)
                    if row["revision"] != before["revision"]:
                        await conn.execute(
                            _REVISION_NEW,
                            ctx.user_id,
                            section.id,
                            row["revision"],
                            blocks,
                            source[:80],
                            now,
                        )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        return _section(row)

    @tenant_query
    async def revisions(self, ctx: TenantContext, section_id: UUID) -> list[Revision]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_SECTION_GET, ctx.user_id, section_id) is None:
                raise LearningNotFound
            rows = await conn.fetch(_REVISIONS, ctx.user_id, section_id)
        return [
            Revision(r["revision"], tuple(_json(r["blocks"]) or ()), r["source"], r["created_at"])
            for r in rows
        ]

    @tenant_query
    async def notes(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Note]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_note(r) for r in await conn.fetch(_NOTES, ctx.user_id, space_id)]

    @tenant_query
    async def get_note(self, ctx: TenantContext, note_id: UUID) -> Note:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_NOTE_GET, ctx.user_id, note_id)
        if row is None:
            raise LearningNotFound
        return _note(row)

    @tenant_query
    async def save_note(
        self, ctx: TenantContext, note: Note, now: datetime, *, expected: int | None = None
    ) -> Note:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _NOTE_NEW,
                        ctx.user_id,
                        note.id,
                        note.space_id,
                        note.title,
                        note.body,
                        note.origin,
                        note.public,
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _NOTE_SET,
                        ctx.user_id,
                        note.id,
                        note.title,
                        note.body,
                        note.origin,
                        note.public,
                        now,
                        expected,
                    )
                    if row is None:
                        raise await _conflict(conn, _NOTE_VERSION, ctx.user_id, note.id)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _note(row)

    @tenant_query
    async def delete_note(
        self, ctx: TenantContext, note_id: UUID, *, expected: int | None = None
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_NOTE_DEL, ctx.user_id, note_id, expected) is None:
                raise await _conflict(conn, _NOTE_VERSION, ctx.user_id, note_id)
