"""Learning content: block checks, outlines from the web, writing, review, finalize (L-03)."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.learning.content import Library, validate_blocks
from mantle.learning.marks import Marks
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_marks_fakes import InMemoryMarkStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Link,
    Membership,
    Node,
    Space,
)

ME, THEM = TenantContext(UUID(int=6001)), TenantContext(UUID(int=6002))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def para(sid: str, text: str, cite: dict[str, object] | None = None) -> dict[str, object]:
    return {"t": "p", "s": [{"sid": sid, "text": text, "cite": cite or {"kind": "unsourced"}}]}


def test_blocks_are_checked() -> None:
    node = str(UUID(int=7))
    good = validate_blocks(
        [
            para(
                "s_a1",
                f"读一页就是一次[[{node}|磁盘 IO]]。",
                {"kind": "calc", "expr": "16384/14≈1170"},
            ),
            {"t": "list", "items": ["最左前缀", "范围查询之后停止"]},
            {"t": "flow", "title": "查询", "steps": [["根", "读 1 页"], ["叶子", "顺序读"]]},
            {"t": "ans30", "text": "B+ 树矮胖、叶子有序。"},
            {"t": "x-unknown-dropped", "junk": 1} if False else {"t": "sum", "text": "小结"},
        ],
        {node},
    )
    assert len(good) == 5 and good[0]["s"][0]["cite"]["kind"] == "calc"  # type: ignore[index]
    bad_cases = [
        [],
        [{"t": "p", "s": []}],
        [para("s_a1", "x"), para("s_a1", "重复的 sid")],
        [para("bad id", "x")],
        [para("s_b1", "x", {"kind": "made-up"})],
        [para("s_b2", "x", {"kind": "source"})],  # no source_id
        [para("s_b3", f"[[{UUID(int=8)}|别人的点]]")],
        [{"t": "list", "items": ["只有一项"]}],
        [{"t": "video"}],
    ]
    for blocks in bad_cases:
        with pytest.raises(InvalidLearning):
            validate_blocks(blocks, {node})


async def library() -> tuple[Library, dict[str, Node], Space]:
    counter = iter(range(1, 10_000))
    web = InMemoryLearningStore()
    lib = Library(
        InMemoryContentStore(), web, lambda: UUID(int=0x6000_0000 + next(counter)), lambda: NOW
    )
    space = await web.save_space(ME, Space(lib.new_id(), "MySQL", "interview"), NOW)
    lib.content.spaces.add((ME.user_id, space.id))  # type: ignore[attr-defined]
    nodes = {}
    for label, role in (
        ("B+ 树", "trunk"),
        ("MVCC", "trunk"),
        ("磁盘页", "detail"),
        ("二叉搜索树", "detail"),
    ):
        nodes[label] = await web.save_node(
            ME, Node(lib.new_id(), label, gist=f"{label}的意思"), NOW
        )
        await web.set_membership(ME, Membership(space.id, nodes[label].id, role), NOW)  # type: ignore[arg-type]
    await web.save_link(ME, Link(lib.new_id(), nodes["磁盘页"].id, nodes["B+ 树"].id, "pre"), NOW)
    await web.save_link(
        ME, Link(lib.new_id(), nodes["二叉搜索树"].id, nodes["B+ 树"].id, "ana"), NOW
    )
    return lib, nodes, space


async def test_outline_write_review_finalize() -> None:
    lib, nodes, space = await library()
    book, chapters = await lib.create_book(ME, space.id, "MySQL 八股", goal="interview")
    assert [c.title for c in chapters] == ["B+ 树", "MVCC"] and book.status == "awaiting_approval"
    first = chapters[0]
    headings = [p["heading"] for p in first.outline["parts"]]  # type: ignore[union-attr,index]
    assert headings == ["先要懂什么", "像什么"] and "由什么组成" in first.outline["missing"]  # type: ignore[operator]
    with pytest.raises(LearningConflict):  # not approved yet
        await lib.write_section(
            ME, first.id, 0, "为什么是 B+ 树", [para("s_c1", "因为矮胖。")], "教材编写"
        )
    approved = await lib.approve_outline(ME, first.id, first.version)
    brief = await lib.writing_brief(ME, approved)
    assert (
        str(approved.id) in brief
        and str(nodes["B+ 树"].id) in brief
        and "learning.section.write" in brief
    )
    one = await lib.write_section(
        ME,
        first.id,
        0,
        "为什么是 B+ 树",
        [para("s_c1", f"[[{nodes['B+ 树'].id}|B+ 树]]矮胖。")],
        "教材编写",
    )
    two = await lib.write_section(
        ME, first.id, 1, "回表", [para("s_d1", "二级索引存主键。")], "教材编写"
    )
    assert (await lib.content.get_chapter(ME, first.id)).status == "draft"
    marked = await lib.review(ME, two.id, "wrong", "", two.version)
    assert marked.feedback == "未写原因"
    rewritten = await lib.write_section(
        ME, first.id, 1, "回表（重写）", [para("s_d1", "二级索引叶子只存主键。")], "教材编写"
    )
    assert (rewritten.review, rewritten.rewrites, rewritten.revision) == ("pending", 1, 2)
    assert [r.revision for r in await lib.content.revisions(ME, two.id)] == [2, 1]
    chapter = await lib.content.get_chapter(ME, first.id)
    with pytest.raises(InvalidLearning):
        await lib.finalize(
            ME, first.id, chapter.version, confirm=False
        )  # a section is not accepted yet
    await lib.review(ME, one.id, "ok", "", one.version)
    final = await lib.finalize(ME, first.id, chapter.version, confirm=True)
    assert final.status == "final" and final.finalized_snapshot is not None
    with pytest.raises(LearningConflict):
        await lib.write_section(ME, first.id, 2, "加一节", [para("s_e1", "x")], "教材编写")
    read = await lib.mark_read(ME, one.id)
    assert read.read_at == NOW
    assert (await lib.content.get_book(ME, book.id)).status == "awaiting_approval"
    second = await lib.approve_outline(ME, chapters[1].id, chapters[1].version)
    assert (await lib.content.get_book(ME, book.id)).status == "generating"
    last = await lib.write_section(ME, second.id, 0, "快照", [para("s_e2", "读视图")], "教材编写")
    await lib.review(ME, last.id, "ok", "", last.version)
    ready = await lib.content.get_chapter(ME, second.id)
    await lib.finalize(ME, ready.id, ready.version, confirm=False)
    assert (await lib.content.books(ME))[0].status == "done"


async def test_text_anchor_uses_visible_unicode_and_the_read_revision() -> None:
    lib, nodes, space = await library()
    book, chapters = await lib.create_book(ME, space.id, "MySQL", goal="interview")
    chapter = await lib.approve_outline(ME, chapters[0].id, chapters[0].version)
    section = await lib.write_section(
        ME,
        chapter.id,
        0,
        "树",
        [para("s_c1", f"🌱[[{nodes['B+ 树'].id}|B+ 树]]矮胖。")],
        "教材编写",
    )
    store = InMemoryMarkStore({(ME.user_id, book.id)}, content=lib.content)
    marks = Marks(store, lib.content, lib.new_id, lambda: NOW)
    anchor = dict(
        chapter_id=str(chapter.id),
        section_id=str(section.id),
        block_idx=0,
        sid="s_c1",
        quote="矮胖",
        offset=5,
    )
    made = await marks.annotate(ME, book.id, anchor, "highlight", expected_revision=1)
    assert made.section_revision == 1 and made.anchor == anchor
    with pytest.raises(LearningNotFound):
        await marks.annotate(THEM, book.id, anchor, "highlight", expected_revision=2)
    with pytest.raises(LearningConflict):
        await marks.annotate(ME, book.id, anchor, "highlight", expected_revision=2)
    for change in ({"offset": 6}, {"sid": "s_c2"}, {"quote": "无关内容"}, {"block_idx": False}):
        with pytest.raises(InvalidLearning):
            await marks.annotate(
                ME, book.id, {**anchor, **change}, "highlight", expected_revision=1
            )
    assert await store.annotations(ME, book.id) == [made]


async def test_books_need_a_trunk_and_stay_private() -> None:
    lib, _, space = await library()
    empty = await lib.web.save_space(ME, Space(lib.new_id(), "空的", "hobby"), NOW)
    lib.content.spaces.add((ME.user_id, empty.id))  # type: ignore[attr-defined]
    with pytest.raises(InvalidLearning):
        await lib.create_book(ME, empty.id, "没有主干")
    with pytest.raises(LearningNotFound):
        await lib.create_book(THEM, space.id, "别人的空间")
    _, chapters = await lib.create_book(ME, space.id, "书")
    for attempt in (
        lib.approve_outline(THEM, chapters[0].id, 1),
        lib.write_section(THEM, chapters[0].id, 0, "x", [para("s_f1", "x")], "bot"),
        lib.content.chapters(THEM, chapters[0].book_id),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
