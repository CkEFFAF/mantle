"""Only the reviewed, public part of finalized material can leave the library (L-12)."""

import io
import re
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import escape
from uuid import UUID

import pytest

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.gateway.routes.learning_site_html import public_page, static_site
from mantle.learning.content import Library
from mantle.learning.sites import Extras, Pictures, build_manifest, preview, publish, reviewed
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, Note, Section
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Link,
    Membership,
    Node,
    Space,
)
from mantle.substrate.learning_sites_fakes import InMemorySiteStore
from mantle.substrate.learning_visuals_fakes import InMemoryVisualStore
from mantle.substrate.learning_visuals_protocol import Visual

ME, THEM = TenantContext(UUID(int=6501)), TenantContext(UUID(int=6502))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)
LATER = NOW + timedelta(minutes=1)
SPACE, BOOK, CHAPTER, SECTION, NODE = (UUID(int=i) for i in range(10, 15))
TERM = f"[[{NODE}|索引]]"


async def finalize(content: InMemoryContentStore) -> Chapter:
    chapter = await content.get_chapter(ME, CHAPTER)
    library = Library(content, InMemoryLearningStore(), lambda: UUID(int=99), lambda: NOW)
    return await library.finalize(ME, chapter.id, chapter.version, confirm=True)


async def world(
    blocks: tuple[JsonObject, ...] | None = None, *, final: bool = True
) -> tuple[InMemoryContentStore, InMemorySiteStore]:
    if blocks is None:
        blocks = ({"t": "sum", "text": TERM},)
    content = InMemoryContentStore({(ME.user_id, SPACE)})
    sites = InMemorySiteStore()
    sites.books.add((ME.user_id, BOOK))
    await content.save_book(ME, Book(BOOK, SPACE, TERM, desc="学习" + TERM), NOW)
    await content.save_chapter(
        ME, Chapter(CHAPTER, BOOK, 0, TERM, (NODE,), "draft", {"private": True}), NOW
    )
    await content.save_section(
        ME,
        Section(SECTION, CHAPTER, 0, TERM, blocks, ({"name": "作者"},), feedback="私下反馈"),
        NOW,
    )
    if final:
        await finalize(content)
    return content, sites


async def test_manifest_filters_every_level_and_strips_term_keys() -> None:
    long_label = "别名" * 21
    blocks: tuple[JsonObject, ...] = (
        {
            "t": "p",
            "s": [
                {"sid": "s_a1", "text": TERM, "cite": {"kind": "link", "id": str(NODE)}},
                {"text": "计算", "cite": {"kind": "calc", "expr": "内部公式"}},
                {"text": "章节", "cite": {"kind": "chapter", "quote": "内部原文"}},
                {"text": "图示", "cite": {"kind": "visual", "visual_id": "内部图解"}},
            ],
        },
        {
            "t": "p",
            "s": [
                {"text": "导入资料", "cite": {"kind": "source", "source_id": "原文"}},
                {"text": "草稿", "cite": {"kind": "unsourced"}},
                {"text": "缺失引用"},
                {"text": "私人讲解", "cite": {"kind": "feynman"}},
                {"text": "论文", "cite": {"kind": "paper"}},
                {"text": "实验", "cite": {"kind": "research"}},
                {"text": "未授权补充", "cite": {"kind": "edited", "orig_cite": {"kind": "link"}}},
            ],
        },
        {"t": "flow", "title": TERM, "steps": [["根", TERM], ["叶", "读取"]], "source": "内部"},
        {
            "t": "cmp",
            "title": TERM,
            "start": TERM,
            "a": {"h": TERM, "steps": [TERM], "end": TERM, "source_id": "内部"},
            "b": {"h": "B", "steps": ["比较"], "end": "完成", "private": True},
        },
        {"t": "list", "items": [TERM, "[[n_k4|磁盘 IO]]", f"[[{NODE}|{long_label}]]"]},
        {"t": "note", "text": TERM},
        {"t": "sum", "text": TERM},
        {"t": "ans30", "text": TERM},
        {"t": "fig", "visual_id": "私人图解"},
        {"t": "board", "notes": "私人板书"},
    )
    content, _ = await world(blocks)
    await content.save_chapter(ME, Chapter(UUID(int=20), BOOK, 1, "草稿章", status="draft"), NOW)
    await content.save_note(ME, Note(UUID(int=21), SPACE, "私人笔记", "仅自己可见"), NOW)
    assert await build_manifest(content, ME, BOOK) == {
        "title": "索引",
        "desc": "学习索引",
        "chapters": [
            {
                "title": "索引",
                "sections": [
                    {
                        "title": "索引",
                        "blocks": [
                            {
                                "t": "p",
                                "s": [
                                    {"text": "索引"},
                                    {"text": "计算", "note": "示意数值"},
                                    {"text": "章节"},
                                    {"text": "图示"},
                                ],
                            },
                            {
                                "t": "flow",
                                "title": "索引",
                                "steps": [["根", "索引"], ["叶", "读取"]],
                            },
                            {
                                "t": "cmp",
                                "title": "索引",
                                "start": "索引",
                                "a": {"h": "索引", "steps": ["索引"], "end": "索引"},
                                "b": {"h": "B", "steps": ["比较"], "end": "完成"},
                            },
                            {"t": "list", "items": ["索引", "磁盘 IO", long_label]},
                            {"t": "note", "text": "索引"},
                            {"t": "sum", "text": "索引"},
                            {"t": "ans30", "text": "索引"},
                        ],
                    }
                ],
            }
        ],
    }


async def test_publish_binds_preview_to_visible_snapshot_and_site_history() -> None:
    content, sites = await world()
    initial = await preview(content, sites, ME, BOOK)
    assert initial.previous == ""
    assert await sites.sites(ME, BOOK) == []
    section = await content.get_section(ME, SECTION)
    await content.save_section(ME, replace(section, read_at=NOW), NOW, expected=section.version)
    assert await preview(content, sites, ME, BOOK) == initial
    first = await publish(content, sites, ME, BOOK, UUID(int=30), UUID(int=31), NOW, initial.digest)
    assert first.slug == UUID(int=31).hex
    assert first.manifest == initial.manifest
    live = await preview(content, sites, ME, BOOK)
    assert live.previous == first.slug and live.digest != initial.digest
    with pytest.raises(LearningConflict):
        await publish(content, sites, ME, BOOK, UUID(int=32), UUID(int=33), LATER, initial.digest)
    assert await sites.sites(ME, BOOK) == [first]

    assert await sites.revoke(ME, BOOK, LATER, expected_slug=first.slug)
    withdrawn = await preview(content, sites, ME, BOOK)
    assert withdrawn.previous == ""
    assert withdrawn.manifest == initial.manifest
    for stale in (initial.digest, live.digest):
        with pytest.raises(LearningConflict):
            await publish(content, sites, ME, BOOK, UUID(int=32), UUID(int=33), LATER, stale)
    assert await sites.sites(ME, BOOK) == [replace(first, revoked_at=LATER)]
    second = await publish(
        content, sites, ME, BOOK, UUID(int=32), UUID(int=33), LATER, withdrawn.digest
    )
    assert not await sites.revoke(ME, BOOK, LATER, expected_slug=first.slug)
    assert (await sites.sites(ME, BOOK))[0] == second


async def test_replacement_needs_fresh_review_and_preserves_the_previous_snapshot() -> None:
    content, sites = await world()
    reviewed = await preview(content, sites, ME, BOOK)
    first = await publish(
        content, sites, ME, BOOK, UUID(int=60), UUID(int=61), NOW, reviewed.digest
    )
    pending = await preview(content, sites, ME, BOOK)
    book = await content.get_book(ME, BOOK)
    await content.save_book(ME, replace(book, title="第二版"), NOW, expected=book.version)
    with pytest.raises(LearningConflict):
        await publish(content, sites, ME, BOOK, UUID(int=62), UUID(int=63), LATER, pending.digest)
    assert await sites.sites(ME, BOOK) == [first]

    revised = await preview(content, sites, ME, BOOK)
    second = await publish(
        content, sites, ME, BOOK, UUID(int=62), UUID(int=63), LATER, revised.digest
    )
    assert second.manifest["title"] == "第二版"
    assert first.manifest["title"] == "索引"
    assert await sites.sites(ME, BOOK) == [second, replace(first, revoked_at=LATER)]


async def test_changed_section_invalidates_final_snapshot_and_old_preview() -> None:
    content, sites = await world()
    before = await preview(content, sites, ME, BOOK)
    old = await content.get_chapter(ME, CHAPTER)
    draft = await content.save_chapter(ME, replace(old, status="draft"), NOW, expected=old.version)
    original = await content.get_section(ME, SECTION)
    revised = replace(original, blocks=({"t": "sum", "text": "新的正文"},))
    await content.save_section(ME, revised, NOW, expected=original.version)
    stale = await content.save_chapter(ME, old, NOW, expected=draft.version)
    with pytest.raises(LearningConflict):
        await preview(content, sites, ME, BOOK)
    await content.save_chapter(ME, draft, NOW, expected=stale.version)
    await finalize(content)
    assert (await preview(content, sites, ME, BOOK)).digest != before.digest
    with pytest.raises(LearningConflict):
        await publish(content, sites, ME, BOOK, UUID(int=35), UUID(int=36), LATER, before.digest)
    assert await sites.sites(ME, BOOK) == []


@pytest.mark.parametrize(
    "snapshot", [None, {"sections": []}, {"sections": [{"id": str(NODE), "revision": 1}]}]
)
async def test_cannot_substitute_or_omit_final_sections(snapshot: JsonObject | None) -> None:
    content, _ = await world()
    old = await content.get_chapter(ME, CHAPTER)
    await content.save_chapter(
        ME, replace(old, finalized_snapshot=snapshot), NOW, expected=old.version
    )
    with pytest.raises(LearningConflict):
        await build_manifest(content, ME, BOOK)


async def test_no_final_chapters_or_archived_book() -> None:
    content, sites = await world(final=False)
    with pytest.raises(InvalidLearning, match="final_chapters"):
        await preview(content, sites, ME, BOOK)
    await finalize(content)
    reviewed = await preview(content, sites, ME, BOOK)
    book = await content.get_book(ME, BOOK)
    await content.save_book(ME, replace(book, status="archived"), NOW, expected=book.version)
    with pytest.raises(InvalidLearning, match="archived"):
        await publish(content, sites, ME, BOOK, UUID(int=40), UUID(int=41), NOW, reviewed.digest)
    assert await sites.sites(ME, BOOK) == []


async def test_foreign_user_cannot_preview_or_replace_a_site() -> None:
    content, sites = await world()
    reviewed = await preview(content, sites, ME, BOOK)
    original = await publish(
        content, sites, ME, BOOK, UUID(int=50), UUID(int=51), NOW, reviewed.digest
    )
    replacement = await preview(content, sites, ME, BOOK)
    with pytest.raises(LearningNotFound):
        await build_manifest(content, THEM, BOOK)
    with pytest.raises(LearningNotFound):
        await preview(content, sites, THEM, BOOK)
    with pytest.raises(LearningNotFound):
        await publish(
            content, sites, THEM, BOOK, UUID(int=52), UUID(int=53), LATER, replacement.digest
        )
    assert await sites.sites(THEM, BOOK) == []
    assert await sites.sites(ME, BOOK) == [original]


def test_public_html_escapes_every_kind_of_public_text() -> None:
    marker = """</title><script>alert("x")</script><img src='bad'>&"""
    fields: list[str] = []

    def field(name: str) -> str:
        fields.append(name + marker)
        return fields[-1]

    blocks: list[JsonObject] = [
        {"t": "p", "s": [{"text": field("正文"), "note": "示意数值"}]},
        {"t": "list", "items": [field("列表")]},
        {"t": "flow", "title": field("流程"), "steps": [[field("步骤"), field("说明")]]},
        {
            "t": "cmp",
            "title": field("比较"),
            "start": field("起点"),
            "a": {"h": field("甲"), "steps": [field("甲步骤")], "end": field("甲末尾")},
            "b": {"h": field("乙"), "steps": [field("乙步骤")], "end": field("乙末尾")},
        },
        {"t": "note", "text": field("提示")},
        {"t": "ans30", "text": field("回答")},
        {"t": "sum", "text": field("总结")},
        {"t": "unsupported", "text": "私人数据"},
    ]
    page = public_page(
        {
            "title": field("书名"),
            "desc": field("简介"),
            "chapters": [
                {
                    "title": field("章节"),
                    "sections": [{"title": field("小节"), "blocks": [*blocks]}],
                },
            ],
        },
        NOW,
    )
    assert all(escape(value) in page for value in fields)
    assert "示意数值" in page
    assert "<script" not in page and "<img" not in page and "私人数据" not in page


OTHER, LOOSE, TODO = (UUID(int=i) for i in range(70, 73))


async def points() -> InMemoryLearningStore:
    """NODE is taught by the final chapter; OTHER is only in the space; TODO is not learned yet."""
    web = InMemoryLearningStore()
    await web.save_space(ME, Space(SPACE, "数据库"), NOW)
    for node, label in ((NODE, "索引"), (OTHER, "B+ 树"), (LOOSE, "别的空间"), (TODO, "待学")):
        await web.save_node(ME, Node(node, label, "一句话", gist="私人释义"), NOW)
    for node in (NODE, OTHER):
        await web.set_membership(ME, Membership(SPACE, node, state="joined"), NOW)
    await web.set_membership(ME, Membership(SPACE, TODO), NOW)
    rows = [
        Link(UUID(int=80), OTHER, NODE, "part", note="私人备注", reason="私人理由"),
        Link(UUID(int=81), NODE, OTHER, "undecided", status="suggested"),
        Link(UUID(int=82), NODE, OTHER, "cause", verified=False),
        Link(UUID(int=83), NODE, OTHER, "ana", status="suggested"),
        Link(UUID(int=84), NODE, LOOSE, "ex"),
        Link(UUID(int=85), NODE, TODO, "pre"),
    ]
    for row in rows:
        await web.save_link(ME, row, NOW)
    return web


async def test_only_public_notes_and_confirmed_links_can_be_added() -> None:
    content, _ = await world()
    web = await points()
    await content.save_note(ME, Note(UUID(int=21), SPACE, "私人笔记", "仅自己可见"), NOW)
    plain = await build_manifest(content, ME, BOOK)
    # Asking for notes adds nothing while none is public.
    assert await build_manifest(content, ME, BOOK, Extras(notes=True), web) == plain
    await content.save_note(ME, Note(UUID(int=22), SPACE, TERM, "可以公开", public=True), NOW)
    assert await build_manifest(content, ME, BOOK) == plain

    partial = await build_manifest(content, ME, BOOK, Extras(True, "partial"), web)
    assert partial["notes"] == [{"title": "索引", "body": "可以公开"}]
    assert partial["map"] == {"nodes": [{"label": "索引", "sense": "一句话"}], "links": []}
    whole = await build_manifest(content, ME, BOOK, Extras(map="all"), web)
    assert whole["map"] == {
        "nodes": [{"label": "B+ 树", "sense": "一句话"}, {"label": "索引", "sense": "一句话"}],
        "links": [{"src": 0, "dst": 1, "type": "part"}],
    }
    assert "私人" not in str(partial) + str(whole)


async def test_the_reviewed_choice_is_what_gets_published() -> None:
    content, sites = await world()
    web = await points()
    seen = await preview(content, sites, ME, BOOK, Extras(map="all"), web)
    with pytest.raises(LearningConflict):
        await reviewed(content, sites, ME, BOOK, seen.digest)
    assert await reviewed(content, sites, ME, BOOK, seen.digest, Extras(map="all"), web) == seen
    assert await sites.sites(ME, BOOK) == []
    live = await publish(
        content,
        sites,
        ME,
        BOOK,
        UUID(int=90),
        UUID(int=91),
        NOW,
        seen.digest,
        Extras(map="all"),
        web,
    )
    assert live.manifest == seen.manifest
    page = public_page(live.manifest, NOW)
    assert "<b>B+ 树</b>：一句话<ul><li>组成 → 索引</li></ul>" in page


async def test_a_site_too_large_to_store_is_refused_before_publishing() -> None:
    content, _ = await world()
    for i in range(18):
        note = Note(UUID(int=200 + i), SPACE, f"笔记 {i}", "长" * 20000, public=True)
        await content.save_note(ME, note, NOW)
    with pytest.raises(InvalidLearning, match="size"):
        await build_manifest(content, ME, BOOK, Extras(notes=True))
    assert await build_manifest(content, ME, BOOK)


async def test_exported_pages_link_only_to_each_other() -> None:
    attack = "../../etc/<script>"
    content, _ = await world(({"t": "sum", "text": attack},))
    await content.save_note(ME, Note(UUID(int=21), SPACE, attack, attack, public=True), NOW)
    manifest = await build_manifest(content, ME, BOOK, Extras(True, "all"), await points())
    data = static_site(manifest, NOW)
    assert static_site(manifest, NOW) == data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        files = {name: archive.read(name).decode() for name in archive.namelist()}
    assert set(files) == {"index.html", "style.css", "chapter-01.html", "notes.html", "map.html"}
    for name, page in files.items():
        assert "<script" not in page
        for target in re.findall(r'(?:href|src)="([^"]*)"', page):
            assert target in files, name
    assert 'href="map.html"' in files["notes.html"]


async def test_reasoning_is_published_and_a_sentence_without_a_source_is_not() -> None:
    said = (
        {
            "t": "p",
            "s": [
                {"text": "那 12 放哪？", "cite": {"kind": "reason"}},
                {"text": "没有出处", "cite": {"kind": "unsourced"}},
            ],
        },
    )
    content, _ = await world(said)
    page = str(await build_manifest(content, ME, BOOK))
    assert "那 12 放哪？" in page and "没有出处" not in page


def _drawing(key: str, number: int, says: tuple[str, ...]) -> Visual:
    spec: JsonObject = {"components": [{"private": "图纸"}], "steps": [{"say": x} for x in says]}
    return Visual(UUID(int=number), SPACE, key, "页分裂", "flow", spec, {"what": "私人讲解"})


async def _pictures(size: int = 0, broken: str = "") -> Pictures:
    visuals = InMemoryVisualStore({(ME.user_id, SPACE)})
    for key, number, says, status in (
        ("fig-a", 100, ("先满了", TERM + "移过去<b>"), "approved"),
        ("fig-b", 101, ("只有一步",), "approved"),
        ("fig-c", 102, ("还是草稿",), "candidate"),
    ):
        made = await visuals.save_visual(ME, _drawing(key, number, says), NOW)
        if status == "approved":
            await visuals.save_visual(ME, replace(made, status="approved"), NOW, expected=1)

    async def draw(specs: list[JsonObject]) -> list[list[str]]:
        return [
            []
            if broken and broken in str(spec)
            else [f"<svg {'x' * size}>{i}<script></svg>" for i, _ in enumerate(spec["steps"])]  # type: ignore[arg-type]
            for spec in specs
        ]

    return Pictures(visuals, draw)


FIGURES: tuple[JsonObject, ...] = (
    {"t": "fig", "visual_id": "fig-a", "caption": "拆成两页", "idea": "私人要求"},
    {"t": "fig", "visual_id": str(UUID(int=101)), "caption": ""},
    {"t": "fig", "visual_id": "fig-c", "caption": "草稿", "idea": "x"},
    {"t": "fig", "visual_id": "gone", "caption": "没有了"},
    {"t": "sum", "text": "完"},
)


async def test_figures_are_added_only_when_chosen_and_only_approved_ones() -> None:
    content, _ = await world(FIGURES)
    pictures = await _pictures()
    plain = await build_manifest(content, ME, BOOK, pictures=pictures)
    assert '"fig"' not in str(plain).replace("'", '"')
    chosen = await build_manifest(content, ME, BOOK, Extras(figures=True), None, pictures)
    blocks = chosen["chapters"][0]["sections"][0]["blocks"]  # type: ignore[index,call-overload]
    assert [b["t"] for b in blocks] == ["fig", "fig", "sum"]  # type: ignore[index,call-overload,union-attr]
    assert blocks[0] == {  # type: ignore[index,call-overload]
        "t": "fig",
        "n": 1,
        "title": "拆成两页",
        "steps": [
            {"svg": "<svg >0<script></svg>", "say": "先满了"},
            {"svg": "<svg >1<script></svg>", "say": "索引移过去<b>"},
        ],
    }
    assert "私人" not in str(chosen) and "图纸" not in str(chosen) and "草稿" not in str(chosen)
    for page in (public_page(chosen, NOW), _export(chosen)):
        # Pictures are inert data, the captions are text, and only several steps get buttons.
        assert "<script" not in page and "移过去&lt;b&gt;" in page
        assert (
            page.count('type="radio"') == 2 and page.count('src="data:image/svg+xml;base64,') == 3
        )
        assert page.count(" checked>") == 1


def _export(manifest: JsonObject) -> str:
    with zipfile.ZipFile(io.BytesIO(static_site(manifest, NOW))) as archive:
        page = archive.read("chapter-01.html").decode()
    assert "img-src data:;" in page and "style=" not in page
    return page


async def test_many_figures_keep_their_last_step_and_a_broken_one_is_left_out() -> None:
    content, _ = await world(FIGURES)
    large = await build_manifest(
        content, ME, BOOK, Extras(figures=True), None, await _pictures(size=250_000)
    )
    assert "先满了" not in str(large) and "索引移过去" in str(large)
    pictures = await _pictures(broken="只有一步")
    rest = await build_manifest(content, ME, BOOK, Extras(figures=True), None, pictures)
    assert "拆成两页" in str(rest) and "页分裂" not in str(rest)
    with pytest.raises(ValueError, match="visual store"):
        await build_manifest(content, ME, BOOK, Extras(figures=True))
