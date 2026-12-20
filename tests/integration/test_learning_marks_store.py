"""Annotation / edit / addition store contract: fake and PostgreSQL (0062)."""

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
from mantle.substrate.learning_content_protocol import Book, Chapter, Section
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_marks import PostgresMarkStore
from mantle.substrate.learning_marks_fakes import InMemoryMarkStore
from mantle.substrate.learning_marks_protocol import Addition, Annotation, Edit, MarkStore
from mantle.substrate.learning_protocol import LearningConflict, LearningNotFound, Space

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 62_000 + n)


@pytest.fixture
async def marks_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.learn_spaces WHERE owner_id=ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> tuple[object, object, MarkStore]:
    if request.param == "postgres":
        db = request.getfixturevalue("marks_db")
        return PostgresLearningStore(db), PostgresContentStore(db), PostgresMarkStore(db)
    content = InMemoryContentStore()
    return InMemoryLearningStore(), content, InMemoryMarkStore(content=content)


async def test_marks_and_isolation(stores: tuple[object, object, MarkStore]) -> None:
    web, content, store = stores
    space = await web.save_space(ME, Space(uid(1), "MySQL", "interview"), NOW)  # type: ignore[attr-defined]
    if isinstance(content, InMemoryContentStore):
        content.spaces.add((ME.user_id, space.id))
    book = await content.save_book(ME, Book(uid(2), space.id, "书"), NOW)  # type: ignore[attr-defined]
    chapter = await content.save_chapter(ME, Chapter(uid(3), book.id, 0, "章"), NOW)  # type: ignore[attr-defined]
    section = await content.save_section(
        ME, Section(uid(4), chapter.id, 0, "节", ({"t": "sum", "text": "小结"},)), NOW
    )  # type: ignore[attr-defined]
    if isinstance(store, InMemoryMarkStore):
        store.books.add((ME.user_id, book.id))
        store.sections.add((ME.user_id, section.id))
    note = await store.save_annotation(
        ME,
        Annotation(
            uid(5),
            book.id,
            {"section_id": str(section.id), "block_idx": 0},
            "comment",
            body="为什么？",
        ),
        NOW,
    )
    replied = await store.save_annotation(
        ME, replace(note, replies=({"who": "me", "text": "因为"},)), NOW, expected=1
    )
    assert replied.version == 2 and [a.id for a in await store.annotations(ME, book.id)] == [
        note.id
    ]
    with pytest.raises(LearningConflict):
        await store.save_annotation(ME, note, NOW, expected=1)
    with pytest.raises(LearningConflict):
        await store.delete_annotation(ME, note.id, expected=1)
    with pytest.raises(LearningConflict):
        await store.save_annotation(ME, replace(note, id=uid(20), section_revision=2), NOW)
    with pytest.raises(LearningNotFound):
        await store.save_annotation(
            ME, replace(note, id=uid(21), anchor={"section_id": str(uid(22))}), NOW
        )
    assert await store.annotations(ME, book.id) == [replied]
    edit = await store.save_edit(
        ME, Edit(uid(6), section.id, 0, {"t": "sum", "text": "小结"}, "新小结"), NOW
    )
    kept = await store.save_edit(ME, replace(edit, state="kept", decided_at=NOW), NOW)
    assert kept.state == "kept" and (await store.get_edit(ME, edit.id)).state == "kept"
    added = await store.save_addition(ME, Addition(uid(7), section.id, 0, "我的补充"), NOW)
    assert [a.id for a in await store.additions(ME, section.id)] == [added.id]
    for attempt in (
        store.annotations(THEM, book.id),
        store.save_annotation(THEM, Annotation(uid(8), book.id, {}, "pin"), NOW),
        store.delete_annotation(THEM, note.id),
        store.edits(THEM, section.id),
        store.get_edit(THEM, edit.id),
        store.save_edit(THEM, Edit(uid(9), section.id, 0, {}, "x"), NOW),
        store.additions(THEM, section.id),
        store.save_addition(THEM, Addition(uid(10), section.id, 0, "x"), NOW),
        store.delete_addition(THEM, added.id),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    await store.delete_annotation(ME, note.id)
    await store.delete_addition(ME, added.id)
    assert (
        await store.annotations(ME, book.id) == [] and await store.additions(ME, section.id) == []
    )
