"""Learning content store contract: fake and PostgreSQL (0059)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, ContentStore, Note, Section
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Space,
)

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)
BLOCK = {"t": "sum", "text": "小结"}


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 59_000 + n)


@pytest.fixture
async def content_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.learn_books WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_notes WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_spaces WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> tuple[ContentStore, LearningStore]:
    if request.param == "postgres":
        db = request.getfixturevalue("content_db")
        return PostgresContentStore(db), PostgresLearningStore(db)
    web = InMemoryLearningStore()
    content = InMemoryContentStore()
    original = web.save_space

    async def save_space(ctx, space, now, *, expected=None):  # type: ignore[no-untyped-def]
        saved = await original(ctx, space, now, expected=expected)
        content.spaces.add((ctx.user_id, saved.id))
        return saved

    web.save_space = save_space  # type: ignore[method-assign]
    return content, web


async def test_books_chapters_sections_revisions_and_isolation(
    stores: tuple[ContentStore, LearningStore],
) -> None:
    content, web = stores
    space = await web.save_space(ME, Space(uid(1), "MySQL", "interview"), NOW)
    book = await content.save_book(ME, Book(uid(2), space.id, "MySQL 八股", "interview"), NOW)
    chapter = await content.save_chapter(
        ME, Chapter(uid(3), book.id, 0, "B+ 树", (uid(9),), outline={"parts": []}), NOW
    )
    with pytest.raises(LearningConflict):
        await content.save_chapter(ME, Chapter(uid(4), book.id, 0, "同一个序号"), NOW)
    section = await content.save_section(
        ME, Section(uid(5), chapter.id, 0, "为什么", (BLOCK,)), NOW, source="agent:教材编写"
    )
    same = await content.save_section(ME, replace(section, review="ok"), NOW, expected=1)
    assert same.revision == 1  # blocks unchanged
    changed = await content.save_section(
        ME, replace(same, blocks=({"t": "sum", "text": "新的小结"},)), NOW, expected=2
    )
    assert changed.revision == 2 and changed.version == 3
    assert [r.revision for r in await content.revisions(ME, section.id)] == [2, 1]
    with pytest.raises(LearningConflict):
        await content.save_section(ME, section, NOW, expected=1)
    assert [b.id for b in await content.books(ME)] == [book.id]
    assert [c.id for c in await content.chapters(ME, book.id)] == [chapter.id]
    assert [s.id for s in await content.sections(ME, chapter.id)] == [section.id]
    # Another account sees and changes nothing.
    assert await content.books(THEM) == []
    for attempt in (
        content.get_book(THEM, book.id),
        content.chapters(THEM, book.id),
        content.get_chapter(THEM, chapter.id),
        content.sections(THEM, chapter.id),
        content.get_section(THEM, section.id),
        content.revisions(THEM, section.id),
        content.save_book(THEM, Book(uid(6), space.id, "借用空间"), NOW),
        content.save_book(THEM, replace(book, title="x"), NOW, expected=1),
        content.delete_book(THEM, book.id),
        content.save_chapter(THEM, Chapter(uid(7), book.id, 1, "x"), NOW),
        content.save_section(THEM, Section(uid(8), chapter.id, 1, "x", (BLOCK,)), NOW),
    ):
        with pytest.raises(LearningNotFound):
            await attempt


async def test_shelf_tracks_concurrent_chapters_and_preserves_archives(
    stores: tuple[ContentStore, LearningStore],
) -> None:
    content, web = stores
    space = await web.save_space(ME, Space(uid(1), "MySQL", "interview"), NOW)
    book = await content.save_book(ME, Book(uid(2), space.id, "课程"), NOW)
    first = await content.save_chapter(ME, Chapter(uid(3), book.id, 0, "索引"), NOW)
    second = await content.save_chapter(ME, Chapter(uid(4), book.id, 1, "锁"), NOW)
    draft = await content.save_chapter(ME, replace(first, status="draft"), NOW, expected=1)
    assert (await content.get_book(ME, book.id)) == book
    queued = await content.save_chapter(ME, replace(second, status="queued"), NOW, expected=1)
    live = await content.get_book(ME, book.id)
    assert (live.status, live.version) == ("generating", 2)
    with pytest.raises(LearningConflict):
        await content.save_book(ME, replace(book, status="archived"), NOW, expected=1)
    with pytest.raises(LearningNotFound):
        await content.save_chapter(THEM, replace(draft, status="final"), NOW, expected=2)
    archived = await content.save_book(ME, replace(live, status="archived"), NOW, expected=2)
    other = await content.save_chapter(ME, replace(queued, status="draft"), NOW, expected=2)
    assert (await content.get_book(ME, book.id)) == archived
    restored = await content.save_book(ME, replace(archived, status="done"), NOW, expected=3)
    assert (restored.status, restored.version) == ("generating", 4)
    await asyncio.gather(
        *(
            content.save_chapter(
                ME, replace(chapter, status="final"), NOW, expected=chapter.version
            )
            for chapter in (draft, other)
        )
    )
    complete = (await content.books(ME))[0]
    assert (complete.status, complete.version) == ("done", 5)
    with pytest.raises(LearningConflict):
        await content.save_chapter(ME, draft, NOW, expected=draft.version)
    assert (await content.get_book(ME, book.id)) == complete
    archived = await content.save_book(ME, replace(complete, status="archived"), NOW, expected=5)
    unarchived = await content.save_book(
        ME, replace(archived, status="awaiting_approval"), NOW, expected=6
    )
    assert unarchived.status == "done"


async def test_only_a_book_that_was_put_away_is_deleted_with_everything_in_it(
    stores: tuple[ContentStore, LearningStore],
) -> None:
    content, web = stores
    space = await web.save_space(ME, Space(uid(1), "MySQL", "interview"), NOW)
    book = await content.save_book(ME, Book(uid(2), space.id, "课程"), NOW)
    kept = await content.save_book(ME, Book(uid(3), space.id, "另一本"), NOW)
    chapter = await content.save_chapter(ME, Chapter(uid(4), book.id, 0, "索引"), NOW)
    section = await content.save_section(ME, Section(uid(5), chapter.id, 0, "主键", (BLOCK,)), NOW)
    with pytest.raises(LearningConflict):
        await content.delete_book(ME, book.id)
    now = await content.get_book(ME, book.id)
    await content.save_book(ME, replace(now, status="archived"), NOW, expected=now.version)
    with pytest.raises(LearningNotFound):
        await content.delete_book(THEM, book.id)
    assert (await content.get_section(ME, section.id)).id == section.id
    await content.delete_book(ME, book.id)
    for gone in (
        content.get_book(ME, book.id),
        content.get_chapter(ME, chapter.id),
        content.get_section(ME, section.id),
        content.delete_book(ME, book.id),
    ):
        with pytest.raises(LearningNotFound):
            await gone
    assert [b.id for b in await content.books(ME)] == [kept.id]
    assert [s.id for s in await web.spaces(ME)] == [space.id]


async def test_finalization_pins_all_sections_and_preserves_read_progress(
    stores: tuple[ContentStore, LearningStore],
) -> None:
    content, web = stores
    space = await web.save_space(ME, Space(uid(1), "MySQL", "interview"), NOW)
    book = await content.save_book(ME, Book(uid(2), space.id, "课程"), NOW)
    chapter = await content.save_chapter(
        ME, Chapter(uid(3), book.id, 0, "索引", status="draft"), NOW
    )
    first = await content.save_section(ME, Section(uid(4), chapter.id, 0, "主键", (BLOCK,)), NOW)
    final = replace(chapter, status="final")
    reviewed = await content.save_section(ME, replace(first, review="ok"), NOW, expected=1)
    with pytest.raises(LearningConflict):
        await content.save_chapter(
            ME, final, NOW, expected=chapter.version, expected_sections={first.id: first.version}
        )
    extra = Section(uid(5), chapter.id, 1, "聚簇索引", (BLOCK,))
    added = await content.save_section(ME, extra, NOW)
    with pytest.raises(LearningConflict):
        await content.save_chapter(
            ME, final, NOW, expected=chapter.version, expected_sections={first.id: reviewed.version}
        )
    assert (await content.get_chapter(ME, chapter.id)).status == "draft"
    versions = {reviewed.id: reviewed.version, added.id: added.version}
    await content.save_chapter(ME, final, NOW, expected=chapter.version, expected_sections=versions)
    with pytest.raises(LearningConflict):
        await content.save_section(ME, replace(extra, id=uid(6), idx=2), NOW)
    with pytest.raises(LearningConflict):
        await content.save_section(ME, replace(added, review="wrong"), NOW, expected=added.version)
    with pytest.raises(LearningConflict):
        await content.save_section(
            ME, replace(added, title="替换正文", read_at=NOW), NOW, expected=added.version
        )
    read = await content.save_section(ME, replace(added, read_at=NOW), NOW, expected=added.version)
    assert read.read_at == NOW and read.revision == added.revision


async def test_notes(stores: tuple[ContentStore, LearningStore]) -> None:
    content, web = stores
    space = await web.save_space(ME, Space(uid(20), "笔记空间", "hobby"), NOW)
    note = await content.save_note(ME, Note(uid(21), space.id, "回表", "[[x|回表]] 多查一次"), NOW)
    edited = await content.save_note(ME, replace(note, body="改过"), NOW, expected=1)
    assert edited.version == 2 and [n.id for n in await content.notes(ME, space.id)] == [note.id]
    assert await content.notes(THEM) == []
    for attempt in (
        content.save_note(THEM, Note(uid(22), space.id, "x", ""), NOW),
        content.save_note(THEM, replace(note, title="x"), NOW, expected=2),
        content.get_note(THEM, note.id),
        content.delete_note(THEM, note.id, expected=1),
        content.delete_note(THEM, note.id),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    with pytest.raises(LearningConflict):
        await content.delete_note(ME, note.id, expected=1)
    assert await content.get_note(ME, note.id) == edited
    await content.delete_note(ME, note.id)
    assert await content.notes(ME) == []
