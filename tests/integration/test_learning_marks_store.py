"""Annotation / edit / addition store contract: fake and PostgreSQL (0062)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, ContentStore, Note, Section
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_marks import PostgresMarkStore
from mantle.substrate.learning_marks_fakes import InMemoryMarkStore
from mantle.substrate.learning_marks_protocol import Addition, Annotation, Edit, MarkStore
from mantle.substrate.learning_protocol import (
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Space,
)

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


async def seed_changes(web: LearningStore, content: ContentStore) -> Section:
    space = await web.save_space(ME, Space(uid(11), "教材", "hobby"), NOW)
    if isinstance(content, InMemoryContentStore):
        content.spaces.add((ME.user_id, space.id))
    book = await content.save_book(ME, Book(uid(12), space.id, "书"), NOW)
    chapter = await content.save_chapter(
        ME, Chapter(uid(13), book.id, 0, "章", status="draft"), NOW
    )
    return await content.save_section(
        ME,
        Section(
            uid(14),
            chapter.id,
            0,
            "数据库",
            ({"t": "sum", "text": "原文"},),
            review="ok",
            read_at=NOW,
        ),
        NOW,
    )


@pytest.fixture
async def changes(
    stores: tuple[LearningStore, ContentStore, MarkStore],
) -> tuple[Section, ContentStore, MarkStore]:
    web, content, store = stores
    return await seed_changes(web, content), content, store


async def test_only_one_kept_revision_original_survives_replay_and_aba(
    changes: tuple[Section, ContentStore, MarkStore],
) -> None:
    section, content, store = changes
    first = await store.save_edit(ME, Edit(uid(15), section.id, 0, section.blocks[0], "新文"), NOW)
    stale = await store.save_edit(ME, replace(first, id=uid(16), edited="另一个提案"), NOW)
    with pytest.raises(LearningConflict):
        await store.save_edit(ME, replace(first, state="kept", edited="换稿"), NOW)
    assert await content.get_section(ME, section.id) == section
    with pytest.raises(LearningNotFound):
        await store.changes(THEM, section.chapter_id)
    with pytest.raises(LearningNotFound):
        await store.save_edit(THEM, replace(first, state="kept"), NOW, expected_revision=1)
    results = await asyncio.gather(
        *[
            store.save_edit(ME, replace(first, state="kept"), NOW, expected_revision=1)
            for _ in range(2)
        ],
        return_exceptions=True,
    )
    assert sum(isinstance(result, LearningConflict) for result in results) == 1
    assert sum(isinstance(result, Edit) for result in results) == 1
    current = await content.get_section(ME, section.id)
    assert current.blocks == ({"t": "sum", "text": "新文"},)
    assert current.revision == current.version == 2
    assert current.review == "pending" and current.read_at is None
    kept = await store.get_edit(ME, first.id)
    assert kept.state == "kept" and kept.section_revision == 2 and kept.decided_at == NOW
    assert (await store.changes(ME, section.chapter_id))[0].edits == (stale, kept)
    await store.save_edit(ME, replace(kept, state="reverted"), NOW, expected_revision=2)
    assert (await content.get_section(ME, section.id)).blocks == section.blocks
    assert [(r.revision, r.source) for r in await content.revisions(ME, section.id)] == [
        (3, f"revert:{first.id}"),
        (2, f"edit:{first.id}"),
        (1, "user"),
    ]
    for replay in (replace(stale, state="kept"), replace(kept, state="reverted")):
        with pytest.raises(LearningConflict):
            await store.save_edit(ME, replay, NOW, expected_revision=3)
    dismissed = await store.save_edit(
        ME, replace(stale, state="dismissed"), NOW, expected_revision=3
    )
    assert dismissed.state == "dismissed"
    assert (await content.get_section(ME, section.id)).revision == 3


async def test_filing_keeps_note_private_atomic_and_bound_to_original_scope(
    changes: tuple[Section, ContentStore, MarkStore],
) -> None:
    section, content, store = changes
    draft = await store.save_addition(ME, Addition(uid(20), section.id, 0, "我的补充"), NOW)
    other = await content.save_section(ME, replace(section, id=uid(21), idx=1), NOW)
    for who, sid in ((THEM, section.id), (ME, other.id)):
        with pytest.raises(LearningNotFound):
            await store.file_addition(who, sid, draft.id, NOW, expected_revision=1, note_id=uid(22))
    # Failure in the note insert must not resolve the draft.
    existing = await content.save_note(ME, Note(uid(23), uid(11), "已有笔记", "别覆盖"), NOW)
    with pytest.raises(LearningConflict):
        await store.file_addition(
            ME, section.id, draft.id, NOW, expected_revision=1, note_id=existing.id
        )
    assert await store.additions(ME, section.id) == [draft]
    assert await content.get_note(ME, existing.id) == existing
    results = await asyncio.gather(
        *[
            store.file_addition(ME, section.id, draft.id, NOW, expected_revision=1, note_id=uid(i))
            for i in (24, 25)
        ],
        return_exceptions=True,
    )
    assert sum(isinstance(result, LearningConflict) for result in results) == 1
    filed = next(r for r in results if isinstance(r, Addition))
    assert filed.state == "note" and filed.note_id is not None
    assert len(await content.notes(ME, uid(11))) == 2
    note = await content.get_note(ME, filed.note_id)
    assert note.space_id == uid(11) and note.origin == "reading" and not note.public
    assert note.created_at == NOW and note.body == draft.text
    assert await content.get_section(ME, section.id) == section
    assert (await store.changes(ME, section.chapter_id))[0].additions == (filed,)
    with pytest.raises(LearningConflict):
        await store.delete_addition(ME, draft.id)
    await content.delete_note(ME, note.id, expected=1)
    assert await store.additions(ME, section.id) == [replace(filed, note_id=None)]
    with pytest.raises(LearningConflict):
        await store.file_addition(ME, section.id, draft.id, NOW, expected_revision=1, note_id=None)


async def test_stale_body_draft_and_final_chapter_do_not_change_text(
    changes: tuple[Section, ContentStore, MarkStore],
) -> None:
    section, content, store = changes
    draft = await store.save_addition(ME, Addition(uid(31), section.id, -1, "第一行\n第二行"), NOW)
    stale = await store.save_addition(ME, replace(draft, id=uid(32)), NOW)
    filed = await store.file_addition(
        ME, section.id, draft.id, NOW, expected_revision=1, note_id=None
    )
    assert filed.section_revision == 2 and filed.state == "body"
    changed = await content.get_section(ME, section.id)
    assert len(changed.blocks) == 2 and changed.blocks[1] == section.blocks[0]
    assert (await content.revisions(ME, section.id))[0].source == f"addition:{draft.id}"
    for revision in (1, 2):
        with pytest.raises(LearningConflict):
            await store.file_addition(
                ME, section.id, stale.id, NOW, expected_revision=revision, note_id=None
            )
    candidate = await store.save_edit(
        ME, Edit(uid(33), section.id, 1, section.blocks[0], "确认前"), NOW
    )
    chapter = await content.get_chapter(ME, section.chapter_id)
    await content.save_chapter(ME, replace(chapter, status="final"), NOW, expected=chapter.version)
    frozen = await store.save_addition(ME, Addition(uid(34), section.id, 1, "仅笔记"), NOW)
    with pytest.raises(LearningConflict):
        await store.save_edit(ME, replace(candidate, state="kept"), NOW)
    with pytest.raises(LearningConflict):
        await store.file_addition(ME, section.id, frozen.id, NOW, expected_revision=2, note_id=None)
    await store.file_addition(ME, section.id, stale.id, NOW, expected_revision=2, note_id=uid(35))
    await store.save_edit(ME, replace(candidate, state="dismissed"), NOW, expected_revision=2)
    assert await content.get_section(ME, section.id) == changed


@pytest.mark.integration
def test_change_upgrade_keeps_preexisting_drafts_unbound(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0080")
        with psycopg.connect(db.admin) as conn:
            conn.execute(
                "INSERT INTO public.learn_spaces(owner_kind,owner_id,id,title,kind,created_at,updated_at) VALUES ('user',%s,%s,'教材','hobby',%s,%s)",
                (OWNER, uid(11), NOW, NOW),
            )
            conn.execute(
                "INSERT INTO public.learn_books(owner_kind,owner_id,id,space_id,title,goal,depth,status,created_at,updated_at) VALUES ('user',%s,%s,%s,'书','hobby','quick','generating',%s,%s)",
                (OWNER, uid(12), uid(11), NOW, NOW),
            )
            conn.execute(
                "INSERT INTO public.learn_chapters(owner_kind,owner_id,id,book_id,idx,title,status,created_at,updated_at) VALUES ('user',%s,%s,%s,0,'章','draft',%s,%s)",
                (OWNER, uid(13), uid(12), NOW, NOW),
            )
            conn.execute(
                "INSERT INTO public.learn_sections(owner_kind,owner_id,id,chapter_id,idx,title,blocks,review,created_at,updated_at) VALUES ('user',%s,%s,%s,0,'节','[]','pending',%s,%s)",
                (OWNER, uid(14), uid(13), NOW, NOW),
            )
            conn.execute(
                "INSERT INTO public.learn_edits(owner_kind,owner_id,id,section_id,block_idx,original,edited,source,created_at,state) VALUES ('user',%s,%s,%s,0,'{}','旧建议','user',%s,'pending')",
                (OWNER, uid(15), uid(14), NOW),
            )
            conn.execute(
                "INSERT INTO public.learn_additions(owner_kind,owner_id,id,section_id,after_block_idx,text,created_at,state) VALUES ('user',%s,%s,%s,0,'旧补充',%s,'draft')",
                (OWNER, uid(16), uid(14), NOW),
            )
        command.upgrade(config, "0081")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(
                "SELECT edited,section_revision FROM public.learn_edits"
            ).fetchall() == [("旧建议", None)]
            assert conn.execute(
                "SELECT text,section_revision,note_id FROM public.learn_additions"
            ).fetchall() == [("旧补充", None, None)]
        command.downgrade(config, "0080")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT edited FROM public.learn_edits").fetchall() == [("旧建议",)]
            assert conn.execute("SELECT text FROM public.learn_additions").fetchall() == [
                ("旧补充",)
            ]
