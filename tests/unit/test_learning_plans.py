"""A plan led by a bot: checked sources, nothing written before it is applied, repeatable (0020)."""

import json
from copy import deepcopy
from dataclasses import replace
from typing import Any, cast
from uuid import UUID

import pytest
from test_learning_duties import ME, NOW, OTHER, OTHER_SPACE, SPACE, SPACE_TARGET, _setup

from mantle.core.protocol import JsonObject
from mantle.gateway.learning_duties import LearningDrafts
from mantle.learning.duties import DUTIES, PLAN, validate_input, validate_output
from mantle.learning.plans import Plans, check_plan, with_paper_text
from mantle.runtime.paper_tools import paper_reading
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import DutyTask
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Source,
)
from mantle.substrate.papers_protocol import Block, PaperNotFound, PaperStore

BOOK, PAPER, BOT = UUID(int=77), UUID(int=78), UUID(int=79)
ASKED: JsonObject = {"topic": "WAL", "goal": "work", "depth": "quick", "web": True}


def plan(own: UUID | None = None) -> dict[str, Any]:
    sources: list[dict[str, Any]] = [
        {
            "key": "w1",
            "title": "Write-Ahead Logging",
            "url": "https://sqlite.org/wal.html",
            "excerpt": "The changes are appended to a separate WAL file.",
            "why": "官方文档",
        },
        {"key": "p1", "title": "ARIES", "paper_id": str(PAPER), "anchors": ["s-1"]},
    ]
    if own:
        sources.append({"key": "m1", "title": "Lecture", "source_id": str(own)})
    return {
        "space_id": str(SPACE),
        "title": "WAL 为什么快",
        "summary": "从顺序写讲起",
        "sources": sources,
        "nodes": [{"label": "sort"}, {"label": "WAL"}, {"label": "检查点"}, {"label": "恢复"}],
        "links": [
            {
                "src": "WAL",
                "dst": "检查点",
                "type": "part",
                "confidence": 0.99,
                "source": "w1",
                "quote": "appended to a separate WAL file",
            }
        ],
        "chapters": [
            {
                "title": "先写日志",
                "trunk": "WAL",
                "parts": [{"kind": "pre", "heading": "已懂的", "labels": ["sort"]}],
                "sources": ["w1", "p1"],
            },
            {
                "title": "恢复",
                "trunk": "恢复",
                "parts": [{"kind": "part", "heading": "组成", "labels": ["检查点"]}],
                "missing": ["崩溃测试"],
                "sources": ["p1"],
            },
        ],
    }


class Papers:
    """One paper of ME with one passage."""

    async def find_blocks(self, ctx: object, key: UUID, anchors: tuple[str, ...]) -> list[Block]:
        if ctx != ME or key != PAPER:
            raise PaperNotFound
        block = Block(seq=0, kind="paragraph", anchor="s-1", text="Repeating history on restart.")
        return [block] if "s-1" in anchors else []


PAPERS = cast(PaperStore, Papers())


def _wrong(where: str, change: Any) -> Any:
    return pytest.param(where, change, id=where)


@pytest.mark.parametrize(
    ("where", "change"),
    [
        _wrong("sources.0.url", lambda p: p["sources"][0].update(url="x" * 2001)),
        _wrong("url", lambda p: p["sources"][0].update(url="file:///etc/passwd")),
        _wrong("sources.0", lambda p: p["sources"][0].update(paper_id=str(PAPER))),
        _wrong("sources.0.excerpt", lambda p: p["sources"][0].update(excerpt=" ")),
        _wrong("sources.1.anchors", lambda p: p["sources"][1].update(anchors=[])),
        _wrong("sources.key", lambda p: p["sources"][1].update(key="w1")),
        _wrong("links.0.quote", lambda p: p["links"][0].update(quote="never said")),
        _wrong("links.0.source", lambda p: p["links"][0].update(source="zz")),
        _wrong("links.0", lambda p: p["links"][0].update(dst="没有")),
        _wrong("nodes.label", lambda p: p["nodes"].append({"label": "WAL"})),
        _wrong("chapters.trunk", lambda p: p["chapters"][1].update(trunk="WAL")),
        _wrong("chapters.1.labels", lambda p: p["chapters"][1].update(trunk="没有")),
        _wrong("chapters.0.sources", lambda p: p["chapters"][0].update(sources=["zz"])),
        _wrong("chapters", lambda p: p.update(chapters=[])),
        _wrong("extra", lambda p: p.update(extra=1)),
    ],
)
def test_a_wrong_plan_names_the_place(where: str, change: Any) -> None:
    raw = plan()
    change(raw)
    with pytest.raises(InvalidLearning) as error:
        check_plan(raw, web=True, own={})
    assert str(error.value) == where


def test_only_a_bot_on_the_web_may_name_pages_and_only_given_materials_count() -> None:
    check_plan(plan(), web=True, own={})
    with pytest.raises(InvalidLearning, match="url"):
        check_plan(plan(), web=False, own={})
    with pytest.raises(InvalidLearning, match="source_id"):
        check_plan(plan(UUID(int=5)), web=True, own={})
    with pytest.raises(InvalidLearning):
        validate_input("learning.write", {"chapter_id": str(SPACE)}, {"web": True})
    assert [name for name, spec in DUTIES.items() if spec.web] == [PLAN]
    assert [name for name, spec in DUTIES.items() if spec.searches] == ["learning.write"]


async def test_passages_come_from_the_learners_own_paper() -> None:
    raw = plan()
    raw["sources"][1]["excerpt"] = "made up"
    checked = check_plan(raw, web=True, own={})
    filled = await with_paper_text(PAPERS, ME, checked)
    assert filled.sources[1].excerpt == "Repeating history on restart."
    with pytest.raises(InvalidLearning, match="paper_id"):
        await with_paper_text(PAPERS, OTHER, checked)
    with pytest.raises(InvalidLearning, match="paper_id"):
        await with_paper_text(None, ME, checked)
    raw["sources"][1]["anchors"] = ["s-1", "s-9"]
    with pytest.raises(InvalidLearning, match="anchors"):
        await with_paper_text(PAPERS, ME, check_plan(raw, web=True, own={}))
    raw = plan()
    raw["links"][0].update(source="p1", quote="not in the paper")
    with pytest.raises(InvalidLearning, match="quote"):
        await with_paper_text(PAPERS, ME, check_plan(raw, web=True, own={}))


async def _ready() -> tuple[LearningDrafts, UUID, JsonObject]:
    drafts, own, _ = await _setup()
    drafts.papers = PAPERS
    data = await drafts.prepare(ME, PLAN, SPACE_TARGET, ASKED)
    return drafts, own, data


async def test_the_bot_sees_this_space_and_hands_in_only_a_proposal() -> None:
    drafts, own, data = await _ready()
    text = json.dumps(data)
    assert "Compare adjacent pairs" in text and "Private other" not in text
    assert {n["label"] for n in cast(list[dict[str, Any]], data["nodes"])} == {"sort", "order"}
    before = len(await drafts.library.web.sources(ME))
    output = cast(JsonObject, plan(own))
    validate_output(PLAN, SPACE_TARGET, data, output)
    saved = await drafts.write(ME, PLAN, SPACE_TARGET, data, output, "Claude")
    assert cast(Any, saved)["sources"][1]["excerpt"] == "Repeating history on restart."
    assert len(await drafts.library.web.sources(ME)) == before
    with pytest.raises(InvalidLearning):
        validate_output(PLAN, SPACE_TARGET, data, {**output, "space_id": str(OTHER_SPACE)})
    with pytest.raises(LearningNotFound):
        await drafts.prepare(OTHER, PLAN, SPACE_TARGET, ASKED)


async def test_copies_of_a_research_project_stay_out_of_a_session_on_the_web() -> None:
    drafts, own, _ = await _setup()
    web = drafts.library.web
    held = Source(UUID(int=77), "Lab", "research", "unpublished result", "f" * 64, SPACE)
    await web.add_source(ME, held, NOW)
    (node,) = [n for n in await web.nodes(ME) if n.label == "sort"]
    await web.save_node(ME, replace(node, gist="unpublished gist"), NOW, expected=node.version)
    data = await drafts.prepare(ME, PLAN, SPACE_TARGET, ASKED)
    assert [s["id"] for s in cast(list[dict[str, Any]], data["sources"])] == [str(own)]
    assert "unpublished" not in json.dumps(data)


async def test_a_returned_plan_comes_with_its_last_version() -> None:
    drafts, _, data = await _ready()
    tasks = drafts.assignments = InMemoryDutyStore({ME.user_id: {BOT}})
    await tasks.assign(ME, PLAN, BOT, NOW)
    task = await tasks.create(ME, DutyTask(BOOK, BOT, PLAN, SPACE_TARGET, data, NOW))
    again: JsonObject = {**ASKED, "previous_id": str(task.id), "instruction": "更深"}
    with pytest.raises(LearningConflict):
        await drafts.prepare(ME, PLAN, SPACE_TARGET, again)
    lease = UUID(int=900)
    await tasks.claim(ME, task.id, lease, NOW)
    await tasks.finish(ME, task.id, lease, "done", cast(JsonObject, plan()), NOW)
    ready = await drafts.prepare(ME, PLAN, SPACE_TARGET, again)
    assert cast(Any, ready["previous"])["title"] == "WAL 为什么快"
    other = {"space_id": str(OTHER_SPACE)}
    with pytest.raises(LearningNotFound):
        await drafts.prepare(ME, PLAN, cast(JsonObject, other), again)
    with pytest.raises(LearningNotFound):
        await drafts.prepare(ME, PLAN, SPACE_TARGET, {**again, "previous_id": str(SPACE)})


async def test_applying_writes_once_and_leaves_out_what_was_dropped() -> None:
    drafts, own, data = await _ready()
    library = drafts.library
    raw = await drafts.resolve_plan(ME, data, cast(JsonObject, plan(own)))
    plans = Plans(library.web, library.content, library.new_id, library.now)
    with pytest.raises(LearningNotFound):
        await plans.apply(OTHER, BOOK, raw, goal="work", depth="quick")
    for bad in ({"drop_chapters": frozenset({0, 1})}, {"drop_sources": frozenset({"zz"})}):
        with pytest.raises(InvalidLearning):
            await plans.apply(ME, BOOK, raw, goal="work", depth="quick", **cast(Any, bad))
    book, chapters = await plans.apply(
        ME, BOOK, raw, goal="work", depth="quick", drop_sources=frozenset({"p1"})
    )
    assert (book.id, book.goal, book.depth) == (BOOK, "work", "quick")
    assert [(c.title, c.status) for c in chapters] == [("先写日志", "queued"), ("恢复", "queued")]
    kept = {s.kind: s for s in await library.web.sources(ME, SPACE)}
    assert kept["web"].url == "https://sqlite.org/wal.html" and "paper" not in kept
    assert chapters[0].outline["sources"] == [str(kept["web"].id)]
    assert chapters[1].outline["sources"] == []
    roles = {m.node_id: m.role for m in await library.web.memberships(ME, SPACE)}
    names = {n.label: roles.get(n.id) for n in await library.web.nodes(ME)}
    # The point the learner already had is reused.
    assert names == {
        "sort": "detail",
        "order": "detail",
        "unrelated": None,
        "WAL": "trunk",
        "检查点": "detail",
        "恢复": "trunk",
    }
    (offer,) = await library.web.links(ME, statuses=("suggested",))
    assert offer.evidence[0].source_id == kept["web"].id

    async def everything() -> tuple[int, ...]:
        web = library.web
        return (
            len(await web.sources(ME)),
            len(await web.nodes(ME)),
            len(await web.links(ME, statuses=("suggested", "accepted"))),
            len(await library.content.chapters(ME, BOOK)),
        )

    count = await everything()
    _, again = await plans.apply(
        ME, BOOK, deepcopy(raw), goal="work", depth="quick", drop_sources=frozenset({"p1"})
    )
    assert again == chapters and await everything() == count

    # Writing starts from the sources chosen for that chapter; without any, from the space's own.
    target: JsonObject = {"chapter_id": str(chapters[0].id)}
    first = await drafts.prepare(ME, "learning.write", target, {})
    assert [s["id"] for s in cast(Any, first["sources"])] == [str(kept["web"].id)]
    target = {"chapter_id": str(chapters[1].id)}
    second = await drafts.prepare(ME, "learning.write", target, {})
    assert len(cast(Any, second["sources"])) == 2


def test_a_plan_can_only_find_and_read_papers() -> None:
    assert [(t.name, t.action_class) for t in paper_reading(PAPERS)] == [
        ("paper.search", "read"),
        ("paper.read", "read"),
    ]
