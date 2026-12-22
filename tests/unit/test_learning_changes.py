"""L-06 changes use only the tenant's reviewed text and explicit decisions."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from itertools import count
from uuid import UUID

import pytest

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.marks import Marks
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, Section
from mantle.substrate.learning_marks_fakes import InMemoryMarkStore
from mantle.substrate.learning_marks_protocol import CHANGE_LIMIT, Addition, Edit
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

NOW = datetime(2026, 12, 20, 3, tzinfo=UTC)
ME, OTHER = TenantContext(UUID(int=1)), TenantContext(UUID(int=2))
SPACE, BOOK, CHAPTER, SECTION, NODE = [UUID(int=i) for i in range(3, 8)]
TEXT = f"[[{NODE}|B 树]]有序。"
SOURCE: JsonObject = {"kind": "source", "source_id": str(UUID(int=12)), "quote": "有序"}
PARA: JsonObject = {
    "t": "p",
    "s": [
        {"sid": "s_ab", "text": TEXT, "cite": SOURCE},
        {"sid": "s_cd", "text": "第二句", "cite": {"kind": "unsourced"}},
    ],
}


@pytest.fixture
async def marks() -> Marks:
    content = InMemoryContentStore({(ME.user_id, SPACE)})
    await content.save_book(ME, Book(BOOK, SPACE, "数据库"), NOW)
    await content.save_chapter(ME, Chapter(CHAPTER, BOOK, 0, "索引", status="draft"), NOW)
    blocks: tuple[JsonObject, ...] = (
        PARA,
        {"t": "note", "text": "原注"},
        {"t": "sum", "text": "原总结"},
        {"t": "ans30", "text": "答"},
        {"t": "list", "items": ["一", "二"]},
        {"t": "fig", "visual_id": "a"},
    )
    await content.save_section(ME, Section(SECTION, CHAPTER, 0, "树", blocks), NOW)
    ids = count(100)
    return Marks(
        InMemoryMarkStore(content=content), content, lambda: UUID(int=next(ids)), lambda: NOW
    )


async def test_generated_suggestion_is_pending_citations_are_retained_and_original_is_restorable(
    marks: Marks,
) -> None:
    before = await marks.content.get_section(ME, SECTION)
    edited = TEXT + "续。\n第二句\n小结"
    candidate = await marks.suggest(
        ME,
        SECTION,
        0,
        edited,
        expected_version=1,
        source="agent:check",
        instruction="example",
        reason="便于理解",
        auto=True,
    )
    assert candidate.auto and candidate.created_at == NOW and candidate.state == "pending"
    assert await marks.content.get_section(ME, SECTION) == before
    with pytest.raises(LearningConflict):
        await marks.decide(ME, candidate.id, "revert", expected_revision=1)
    kept = await marks.decide(ME, candidate.id, "keep", expected_revision=1)
    assert kept.decided_at == NOW and kept.section_revision == 2
    changed = await marks.content.get_section(ME, SECTION)
    assert changed.blocks[0]["s"] == [
        {
            "sid": "s_ab",
            "text": TEXT + "续。",
            "cite": {"kind": "edited", "edit_id": str(candidate.id), "orig_cite": SOURCE},
        },
        {"sid": "s_cd", "text": "第二句", "cite": {"kind": "unsourced"}},
        {
            "sid": f"s_{candidate.id.hex[-15:]}2",
            "text": "小结",
            "cite": {"kind": "edited", "edit_id": str(candidate.id), "orig_cite": None},
        },
    ]
    for action in ("keep", "dismiss", "revert"):
        with pytest.raises(LearningConflict):
            await marks.decide(ME, candidate.id, action, expected_revision=1)
    restored = await marks.decide(ME, candidate.id, "revert", expected_revision=2)
    assert restored.state == "reverted" and restored.section_revision == 3
    assert (await marks.content.get_section(ME, SECTION)).blocks == before.blocks
    with pytest.raises(LearningConflict):
        await marks.decide(ME, candidate.id, "revert", expected_revision=3)


async def test_current_content_wins_over_stale_drafts_undo_and_legacy_rows(marks: Marks) -> None:
    first = await marks.suggest(ME, SECTION, 1, "修正", expected_revision=1)
    waiting = await marks.suggest(ME, SECTION, 2, "后置", expected_revision=1)
    draft = await marks.add(ME, SECTION, 1, "补充", expected_revision=1)
    await marks.decide(ME, first.id, "keep", expected_revision=1)
    for attempt in (
        marks.suggest(ME, SECTION, 1, "过期", expected_revision=1),
        marks.suggest(ME, SECTION, 1, "过期", expected_version=1),
        marks.add(ME, SECTION, 1, "过期", expected_revision=1),
        marks.file(ME, SECTION, draft.id, "body", expected_revision=2),
        marks.file(ME, SECTION, draft.id, "note", expected_revision=1),
        marks.decide(ME, waiting.id, "keep", expected_revision=2),
    ):
        with pytest.raises(LearningConflict):
            await attempt
    assert (await marks.decide(ME, waiting.id, "dismiss", expected_revision=2)).state == "dismissed"
    note = await marks.file(ME, SECTION, draft.id, "note", expected_revision=2)
    assert note.note_id and (await marks.content.get_note(ME, note.note_id)).body == "补充"
    second = await marks.suggest(ME, SECTION, 1, "其他更新", expected_revision=2)
    await marks.decide(ME, second.id, "keep", expected_revision=2)
    with pytest.raises(LearningConflict):
        await marks.decide(ME, first.id, "revert", expected_revision=3)
    section = await marks.content.get_section(ME, SECTION)
    assert section.blocks[1]["text"] == "其他更新"
    # Unversioned rows must never be applied by guessing from matching words.
    with pytest.raises(LearningConflict):
        replace(second, original=section.blocks[1], section_revision=None).apply(section, "kept")
    with pytest.raises(LearningConflict):
        replace(draft, section_revision=None).apply(section)


@pytest.mark.parametrize(
    ("idx", "text"),
    [
        (0, "x" * 301),
        (0, "x\n" * 8 + "x"),
        (0, "x\n\nx"),
        (0, "x\x00y"),
        (0, f"[[{UUID(int=97)}|外来链接]]"),
        (0, TEXT + "\n第二句"),
        (1, "x" * 201),
        (2, "x" * 121),
        (3, "x" * 301),
        (4, "x"),
        (4, "x" * 201 + "\nx"),
        (4, "x\n" * 8 + "x"),
        (5, "不能改图"),
        (-1, "x"),
        (7, "x"),
        (0, " "),
    ],
)
async def test_invalid_edits_are_not_saved_or_silently_truncated(
    marks: Marks, idx: int, text: str
) -> None:
    with pytest.raises(InvalidLearning):
        await marks.suggest(ME, SECTION, idx, text, expected_revision=1)
    assert await marks.store.edits(ME, SECTION) == []
    assert (await marks.content.get_section(ME, SECTION)).revision == 1


async def test_body_addition_has_new_ids_and_no_attribution_to_source(marks: Marks) -> None:
    draft = await marks.add(ME, SECTION, 0, "甲" * 300 + "\n乙", expected_revision=1)
    before = await marks.content.get_section(ME, SECTION)
    assert len(before.blocks) == 6
    filed = await marks.file(ME, SECTION, draft.id, "body", expected_revision=1)
    assert filed.note_id is None and filed.section_revision == 2
    after = await marks.content.get_section(ME, SECTION)
    assert after.blocks[0] == before.blocks[0] and after.blocks[2:] == before.blocks[1:]
    assert after.blocks[1] == {
        "t": "p",
        "s": [
            {"sid": f"s_{draft.id.hex[-15:]}0", "text": "甲" * 300, "cite": {"kind": "unsourced"}},
            {"sid": f"s_{draft.id.hex[-15:]}1", "text": "乙", "cite": {"kind": "unsourced"}},
        ],
    }
    with pytest.raises(LearningConflict):
        await marks.file(ME, SECTION, draft.id, "note", expected_revision=2)
    assert not await marks.content.notes(ME)
    too_long = await marks.add(ME, SECTION, 1, "字" * 2000, expected_revision=2)
    with pytest.raises(InvalidLearning):
        await marks.file(ME, SECTION, too_long.id, "body", expected_revision=2)
    saved = await marks.file(ME, SECTION, too_long.id, "note", expected_revision=2)
    assert saved.note_id and (await marks.content.get_note(ME, saved.note_id)).body == "字" * 2000
    assert await marks.content.get_section(ME, SECTION) == after


async def test_drafts_obey_ownership_limits_and_reject_malformed_requests(marks: Marks) -> None:
    edit = await marks.suggest(
        ME, SECTION, 4, "一\n三", instruction="custom:替换", expected_revision=1
    )
    draft = await marks.add(ME, SECTION, 0, "一条补充", expected_revision=1)
    for attempt in (
        marks.suggest(OTHER, SECTION, 0, "非本人", expected_revision=2),
        marks.add(OTHER, SECTION, 0, "非本人", expected_revision=2),
        marks.file(OTHER, SECTION, draft.id, "note", expected_revision=2),
        marks.decide(OTHER, edit.id, "keep", expected_revision=2),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    for attempt in (
        marks.add(ME, SECTION, 6, "x", expected_revision=1),
        marks.add(ME, SECTION, 0, "", expected_revision=1),
        marks.add(ME, SECTION, 0, "x" * 2001, expected_revision=1),
        marks.add(ME, SECTION, 0, TEXT, expected_revision=1),
        marks.suggest(ME, SECTION, 0, "x", instruction="custom: "),
        marks.suggest(ME, SECTION, 0, "x", reason="a" * 301),
        marks.suggest(ME, SECTION, 0, "x", source="unverified"),
    ):
        with pytest.raises(InvalidLearning):
            await attempt
    results = await asyncio.gather(
        *[marks.suggest(ME, SECTION, 1, str(n), expected_revision=1) for n in range(CHANGE_LIMIT)],
        return_exceptions=True,
    )
    assert sum(isinstance(r, Edit) for r in results) == CHANGE_LIMIT - 2
    assert sum(isinstance(r, LearningConflict) for r in results) == 2
    extras = await asyncio.gather(
        *[marks.add(ME, SECTION, 0, str(n), expected_revision=1) for n in range(CHANGE_LIMIT)],
        return_exceptions=True,
    )
    assert sum(isinstance(r, Addition) for r in extras) == CHANGE_LIMIT - 1
    assert sum(isinstance(r, LearningConflict) for r in extras) == 1
    changes = await marks.store.changes(ME, CHAPTER)
    assert edit in changes[0].edits and draft in changes[0].additions
    await marks.decide(ME, edit.id, "keep", expected_revision=1)
    assert (await marks.content.get_section(ME, SECTION)).blocks[4] == {
        "t": "list",
        "items": ["一", "三"],
    }


async def test_suggestion_cannot_mutate_nested_original_or_bypass_size_limits(marks: Marks) -> None:
    edit = await marks.suggest(ME, SECTION, 0, "新句", expected_revision=1)
    sentences = edit.original["s"]
    assert isinstance(sentences, list) and isinstance(sentences[0], dict)
    sentences[0]["text"] = "篡改"
    stored = await marks.store.get_edit(ME, edit.id)
    assert stored.original == PARA and edit.original != PARA
    assert (await marks.content.get_section(ME, SECTION)).blocks[0] == PARA
    with pytest.raises(LearningConflict):
        await marks.store.save_edit(ME, replace(edit, state="kept"), NOW, expected_revision=1)
    await marks.decide(ME, edit.id, "dismiss", expected_revision=1)
    section = await marks.content.get_section(ME, SECTION)
    # Model a near-limit chapter. The combined body must fit even though
    # the draft itself is legal, and it can still be kept privately.
    full = await marks.content.save_section(
        ME,
        replace(section, blocks=({"t": "sum", "text": "摘录"},) * 64),
        NOW,
        expected=section.version,
    )
    extra = await marks.add(ME, SECTION, 0, "一行补充", expected_revision=full.revision)
    with pytest.raises(InvalidLearning):
        await marks.file(ME, SECTION, extra.id, "body", expected_revision=full.revision)
    assert await marks.content.get_section(ME, SECTION) == full
    assert (
        await marks.file(ME, SECTION, extra.id, "note", expected_revision=full.revision)
    ).note_id


async def test_a_comment_can_be_reworded_and_a_bot_answer_is_signed(marks: Marks) -> None:
    anchor: JsonObject = {
        "chapter_id": str(CHAPTER),
        "section_id": str(SECTION),
        "block_idx": 0,
        "sid": "s_cd",
        "quote": "第二句",
        "offset": 0,
    }
    marks.store.books.add((ME.user_id, BOOK))  # type: ignore[attr-defined]
    made = await marks.annotate(ME, BOOK, anchor, "comment", expected_revision=1, body="原话")
    replied = await marks.reply(ME, BOOK, made.id, "答" * 1500, 1, bot=(UUID(int=77), "学习教练"))
    assert replied.replies[0]["who"] == f"bot:{UUID(int=77)}"
    assert replied.replies[0]["name"] == "学习教练"
    with pytest.raises(InvalidLearning):  # Only an answer may be that long.
        await marks.reply(ME, BOOK, made.id, "我" * 1500, 2)
    changed = await marks.rewrite_comment(ME, BOOK, made.id, " 新的话 ", 2)
    assert (changed.body, changed.version, changed.replies) == ("新的话", 3, replied.replies)
    for body, expected, error in (
        ("过期", 2, LearningConflict),
        (" ", 3, InvalidLearning),
        ("x" * 2001, 3, InvalidLearning),
    ):
        with pytest.raises(error):
            await marks.rewrite_comment(ME, BOOK, made.id, body, expected)
    with pytest.raises(LearningNotFound):
        await marks.rewrite_comment(OTHER, BOOK, made.id, "别人", 3)
    plain = await marks.annotate(ME, BOOK, anchor, "highlight", expected_revision=1)
    with pytest.raises(InvalidLearning):
        await marks.rewrite_comment(ME, BOOK, plain.id, "勾画没有文字", 1)


async def test_keeping_one_version_drops_the_others_of_the_same_writer(marks: Marks) -> None:
    first, second = [
        await marks.suggest(ME, SECTION, 1, text, source="agent:Writer") for text in ("一", "二")
    ]
    own = await marks.suggest(ME, SECTION, 1, "我的")
    await marks.decide(ME, second.id, "keep", expected_revision=1)
    states = {e.id: e.state for e in await marks.store.edits(ME, SECTION)}
    assert states == {first.id: "dismissed", second.id: "kept", own.id: "pending"}
