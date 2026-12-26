"""Shared checks for session-free learning candidates, with no external services."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi import Request
from pydantic import JsonValue, SecretBytes

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.gateway.learning_duties import LearningDrafts
from mantle.gateway.routes import duties as routes
from mantle.learning.content import Library, validate_blocks
from mantle.learning.duties import DUTIES, validate_input, validate_output
from mantle.learning.exams import Exams
from mantle.learning.marks import Marks
from mantle.learning.practice import Practice
from mantle.learning.reading import section_text
from mantle.learning.sources import Sources
from mantle.learning.visuals import Visuals
from mantle.learning.workshop import figures_of, next_of
from mantle.substrate.auth_fakes import InMemoryAuthStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, Section
from mantle.substrate.learning_exam_fakes import InMemoryExamStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_marks_fakes import InMemoryMarkStore
from mantle.substrate.learning_practice_fakes import InMemoryPracticeStore
from mantle.substrate.learning_protocol import (
    Evidence,
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Link,
    Membership,
    Node,
    Source,
    Space,
)
from mantle.substrate.learning_visuals_fakes import InMemoryVisualStore

NOW = datetime(2026, 12, 19, tzinfo=UTC)
ME, OTHER = TenantContext(UUID(int=1)), TenantContext(UUID(int=2))
SPACE, BOOK, CHAPTER, N1, N2, OTHER_SPACE, OUTSIDE = (UUID(int=i) for i in range(3, 10))
CHAPTER_TARGET: JsonObject = {"chapter_id": str(CHAPTER)}
SPACE_TARGET: JsonObject = {"space_id": str(SPACE)}


async def _setup(*, outline: bool = False) -> tuple[LearningDrafts, UUID, UUID]:
    ids = iter(range(100, 1000))

    def new_id() -> UUID:
        return UUID(int=next(ids))

    def now() -> datetime:
        return NOW

    web = InMemoryLearningStore()
    content = InMemoryContentStore({(ME.user_id, SPACE)})
    for space in (SPACE, OTHER_SPACE):
        await web.save_space(ME, Space(space, str(space)), NOW)
    for key, label in ((N1, "sort"), (N2, "order"), (OUTSIDE, "unrelated")):
        await web.save_node(ME, Node(key, label), NOW)
        await web.set_membership(ME, Membership(SPACE if key != OUTSIDE else OTHER_SPACE, key), NOW)
    await web.save_link(ME, Link(new_id(), N1, N2, "pre", note="Compare first"), NOW)
    await web.save_link(ME, Link(new_id(), N1, OUTSIDE, "part", note="Private other space"), NOW)
    await content.save_book(ME, Book(BOOK, SPACE, "Sorting"), NOW)
    await content.save_chapter(
        ME,
        Chapter(CHAPTER, BOOK, 0, "Algorithms", (N1, N2), "outline" if outline else "queued"),
        NOW,
    )
    sources = Sources(web, new_id, now)
    source = await sources.add(ME, "Lecture", "Compare adjacent pairs", space_id=SPACE)
    nearby = await sources.add(
        ME, "Private other material", "Private other details", space_id=OTHER_SPACE
    )
    return (
        LearningDrafts(
            Library(content, web, new_id, now),
            Exams(
                InMemoryExamStore({(ME.user_id, BOOK)}),
                content,
                Practice(InMemoryPracticeStore(), web, new_id, now),
                new_id,
                now,
            ),
            Marks(InMemoryMarkStore(), content, new_id, now),
            Visuals(InMemoryVisualStore({(ME.user_id, SPACE)}), web, new_id, now),
        ),
        source.id,
        nearby.id,
    )


def _section(source: UUID, **extra: object) -> JsonObject:
    return {
        "chapter_id": str(CHAPTER),
        "idx": 0,
        "title": "Adjacent pairs",
        "blocks": [
            {
                "t": "p",
                "s": [
                    {
                        "sid": "s_ab",
                        "text": "Compare neighbors.",
                        "cite": {
                            "kind": "source",
                            "source_id": str(source),
                            "quote": "adjacent pairs",
                            "range": [8, 22],
                            **cast(JsonObject, extra),
                        },
                    }
                ],
            },
            {"t": "step", "text": "How does one pass go?"},
            {"t": "flow", "title": "One pass", "steps": [["Compare", "two"], ["Swap", "them"]]},
            {"t": "step", "text": "So when is it sorted?"},
            {"t": "note", "text": "One pass is not enough."},
            {"t": "sum", "text": "Neighbors are compared."},
        ],
    }


@pytest.mark.parametrize("name", list(DUTIES))
def test_duty_schemas_and_user_requests_are_closed(name: str) -> None:
    spec = DUTIES[name]
    assert spec.schema["additionalProperties"] is False
    assert spec.version == 1
    with pytest.raises(InvalidLearning):
        validate_input(name, {spec.subject_key: str(CHAPTER)}, {"nodes": []})
    with pytest.raises(InvalidLearning):
        validate_input(name, {spec.subject_key: str(CHAPTER), "override": "x"}, {})
    with pytest.raises(InvalidLearning):
        validate_input(name, {spec.subject_key: "invalid"}, {})
    with pytest.raises(InvalidLearning):
        validate_output(name, {spec.subject_key: str(CHAPTER)}, {}, {"publish": True})


async def test_snapshots_reject_other_owners_and_other_spaces() -> None:
    service, source, nearby = await _setup()
    targets: tuple[tuple[str, JsonObject], ...] = (
        ("learning.write", CHAPTER_TARGET),
        ("learning.extract", {"source_id": str(source)}),
        ("learning.visual", SPACE_TARGET),
    )
    for duty, subject in targets:
        with pytest.raises(LearningNotFound):
            await service.prepare(OTHER, duty, subject, {})
    with pytest.raises(LearningNotFound):
        await service.prepare(ME, "learning.write", CHAPTER_TARGET, {"source_ids": [str(nearby)]})
    snap = await service.prepare(ME, "learning.write", CHAPTER_TARGET, {})
    assert "Private other" not in str(snap)
    assert str(OUTSIDE) not in str(snap)
    assert str(source) in str(snap) and str(nearby) not in str(snap)
    with pytest.raises(LearningConflict):
        await service.write(
            ME,
            "learning.write",
            CHAPTER_TARGET,
            {**snap, "sources": []},
            _section(source),
            "author",
        )
    with pytest.raises(LearningNotFound):
        await service.write(
            OTHER, "learning.write", CHAPTER_TARGET, snap, _section(source), "author"
        )
    assert not await service.library.content.sections(ME, CHAPTER)


async def test_require_literal_quotes_from_the_granted_copy_and_exact_target() -> None:
    service, source, nearby = await _setup()
    duty = "learning.write"
    snap = await service.prepare(ME, duty, CHAPTER_TARGET, {})
    invalid_cases: tuple[JsonObject, ...] = (
        _section(nearby),
        _section(source, quote="unrelated"),
        _section(source, range=[0, 6]),
        _section(source, quote=""),
        _section(source, unknown=True),
        {**_section(source), "idx": 1},
        {**_section(source), "chapter_id": str(OUTSIDE)},
        {**_section(source), "blocks": [{"t": "fig", "visual_id": str(OUTSIDE)}]},
    )
    for invalid in invalid_cases:
        with pytest.raises(InvalidLearning):
            await service.write(ME, duty, CHAPTER_TARGET, snap, invalid, "author")
    assert not await service.library.content.sections(ME, CHAPTER)
    saved = await service.write(ME, duty, CHAPTER_TARGET, snap, _section(source), "author")
    section = await service.library.content.get_section(ME, UUID(str(saved["draft_id"])))
    assert section.review == "pending"
    with pytest.raises(LearningConflict):
        await service.write(ME, duty, CHAPTER_TARGET, snap, _section(source), "author")
    chapter = await service.library.content.get_chapter(ME, CHAPTER)
    with pytest.raises(LearningConflict):
        await service.library.write_section(
            ME,
            CHAPTER,
            0,
            "overwrite",
            _section(source)["blocks"],
            "author",
            expected_chapter=chapter.version,
        )
    assert await service.library.content.get_section(ME, section.id) == section


async def test_outline_write_review_rewrite_and_voice_never_finalize() -> None:
    service, source, _ = await _setup(outline=True)
    with pytest.raises(LearningConflict):
        await service.prepare(ME, "learning.write", CHAPTER_TARGET, {})
    snap = await service.prepare(ME, "learning.outline", CHAPTER_TARGET, {})
    output: JsonObject = {
        **CHAPTER_TARGET,
        "parts": [{"kind": "pre", "heading": "Prerequisites", "labels": ["order"]}],
    }
    await service.write(ME, "learning.outline", CHAPTER_TARGET, snap, output, "author")
    chapter = await service.library.content.get_chapter(ME, CHAPTER)
    assert chapter.status == "outline" and chapter.outline["parts"] == output["parts"]
    await service.library.approve_outline(ME, CHAPTER, chapter.version)
    with pytest.raises(LearningConflict):
        await service.write(ME, "learning.outline", CHAPTER_TARGET, snap, output, "author")
    data = await service.prepare(ME, "learning.write", CHAPTER_TARGET, {})
    made = await service.write(
        ME, "learning.write", CHAPTER_TARGET, data, _section(source), "author"
    )
    section_id = UUID(str(made["draft_id"]))
    subject: JsonObject = {"section_id": str(section_id)}
    cast(InMemoryMarkStore, service.marks.store).sections.add((ME.user_id, section_id))
    review = await service.prepare(ME, "learning.check", subject, {})
    issue: JsonObject = {
        "sid": "s_ab",
        "kind": "overclaims",
        "quote": "Compare",
        "why": "clarify",
        "suggestion": "state order",
    }
    with pytest.raises(InvalidLearning):
        validate_output(
            "learning.check", subject, review, {**subject, "issues": [{**issue, "sid": "s_xx"}]}
        )
    result = await service.write(
        ME, "learning.check", subject, review, {**subject, "issues": [issue]}, "reviewer"
    )
    assert result["status"] == "draft" and result["draft_id"] is None
    rewrite = await service.prepare(ME, "learning.rewrite", subject, {})
    edit = await service.write(
        ME,
        "learning.rewrite",
        subject,
        rewrite,
        {**subject, "edited": "Compare adjacent pairs.", "block_idx": 0},
        "author",
    )
    suggestion = await service.marks.store.get_edit(ME, UUID(str(edit["draft_id"])))
    assert suggestion.state == "pending" and not suggestion.auto
    voice = await service.prepare(ME, "learning.voice", subject, {})
    with pytest.raises(InvalidLearning):
        validate_output(
            "learning.voice", subject, voice, {**subject, "beats": [[0, 1, "text", [["inject"]]]]}
        )
    cast(InMemoryVisualStore, service.visuals.store).sections.add((ME.user_id, section_id))
    marks = [["g", 40, 40, 2, 3, 20], ["f", 0, 1, 2, "hi"], ["t", 40, 20, "pairs"]]
    result = await service.write(
        ME,
        "learning.voice",
        subject,
        voice,
        {**subject, "beats": [[0, 1, "say it", marks]]},
        "speaker",
    )
    (lesson,) = await service.visuals.store.lessons(ME, section_id)
    assert result["draft_id"] == str(lesson.id) and lesson.beats[0][3] == marks  # type: ignore[index]
    assert lesson.title == str(voice["section_title"])
    section = await service.library.content.get_section(ME, section_id)
    assert section.review == "pending" and section.revision == 1


async def test_extraction_never_commits_nodes_and_links() -> None:
    service, source, _ = await _setup()
    target: JsonObject = {"source_id": str(source)}
    data = await service.prepare(ME, "learning.extract", target, {})
    draft: JsonObject = {
        **target,
        "nodes": [{"label": "compare"}, {"label": "pair"}],
        "links": [
            {
                "src": "compare",
                "dst": "pair",
                "type": "pre",
                "reason": "example",
                "quote": "Compare adjacent pairs",
                "confidence": 1.0,
            }
        ],
    }
    with pytest.raises(InvalidLearning):
        validate_output("learning.extract", target, data, {**draft, "space_id": str(OTHER_SPACE)})
    before = await service.library.web.nodes(ME)
    result = await service.write(ME, "learning.extract", target, data, draft, "author")
    assert result["result"] == draft and result["status"] == "draft"
    assert await service.library.web.nodes(ME) == before


VISUAL: JsonObject = {
    **SPACE_TARGET,
    "key": "pair",
    "title": "pair",
    "kind": "flow",
    "node_ids": [str(N1)],
    "spec": {"components": [{"type": "box"}], "steps": [{"caption": "1"}]},
    "explanation": {
        "what": "why",
        "steps": ["1"],
        "legend": "legend",
        "remember": "yes",
        "myths": ["a", "b"],
        "quiz": {"q": "Q", "a": "A"},
    },
}


async def test_question_and_visual_check_ownership_and_stay_candidates() -> None:
    service, _, _ = await _setup()
    data = await service.prepare(ME, "learning.questions", CHAPTER_TARGET, {})
    question: JsonObject = {
        "book_id": str(BOOK),
        "chapter_idx": 0,
        "type": "single",
        "body": {"q": "Pick", "options": ["A", "B"]},
        "answer": {"index": 0},
    }
    bad_cases: tuple[JsonObject, ...] = (
        {"chapter_idx": 1},
        {"answer": {"index": 3}},
        {"node_id": str(OUTSIDE)},
        {"status": "approved"},
    )
    for bad in bad_cases:
        with pytest.raises(InvalidLearning):
            validate_output("learning.questions", CHAPTER_TARGET, data, {**question, **bad})
    result = await service.write(
        ME, "learning.questions", CHAPTER_TARGET, data, question, "examiner"
    )
    q = await service.exams.store.get_question(ME, UUID(str(result["draft_id"])))
    assert q.status == "draft" and not await service.exams.store.questions(ME, BOOK)
    data = await service.prepare(ME, "learning.visual", SPACE_TARGET, {})
    visual = VISUAL
    bad_vis_cases: tuple[JsonObject, ...] = (
        {"node_ids": [str(OUTSIDE)]},
        {"spec": {"components": [{"type": "script"}]}},
        {"origin": "user"},
    )
    for bad_vis in bad_vis_cases:
        with pytest.raises(InvalidLearning):
            validate_output("learning.visual", SPACE_TARGET, data, {**visual, **bad_vis})
    result = await service.write(ME, "learning.visual", SPACE_TARGET, data, visual, "illustrator")
    saved = await service.visuals.store.get_visual(ME, UUID(str(result["draft_id"])))
    assert saved.status == "candidate"


async def test_a_section_follows_its_part_and_is_more_than_paragraphs() -> None:
    service, source, _ = await _setup()
    content, duty = service.library.content, "learning.write"
    chapter = await content.get_chapter(ME, CHAPTER)
    parts: list[JsonValue] = [
        {"kind": "part", "heading": h, "labels": ["sort"]} for h in ("Why", "How")
    ]
    await content.save_chapter(
        ME, replace(chapter, outline={"parts": parts}), NOW, expected=chapter.version
    )
    book = await content.get_book(ME, BOOK)
    await content.save_book(ME, replace(book, goal="interview"), NOW, expected=book.version)
    data = await service.prepare(ME, duty, CHAPTER_TARGET, {})
    asked = cast(JsonObject, data["section"])
    assert (asked["part"], asked["number"], asked["of"], asked["last"]) == (parts[0], 1, 2, False)
    draft = _section(source)
    blocks = cast(list[JsonObject], draft["blocks"])
    opening, step, flow, second, note, end = blocks
    for kept, missing in (
        ([opening], "流程"),
        ([step, flow, second, note, end], "先用一段话"),
        ([opening, step, flow, end], "2 个步骤"),
        ([opening, step, second, flow, end], "后面要有"),
        ([opening, step, flow, second], "后面要有"),
        ([opening, step, flow, second, note], "sum"),
    ):
        with pytest.raises(InvalidLearning, match=missing):
            validate_output(duty, CHAPTER_TARGET, data, {**draft, "blocks": [*kept]})
    # A task from before sections followed the outline is judged by the old rule.
    old = {k: v for k, v in data.items() if k != "section"}
    validate_output(duty, CHAPTER_TARGET, old, {**draft, "blocks": blocks[:1]})
    await service.write(ME, duty, CHAPTER_TARGET, data, draft, "Writer")

    data = await service.prepare(ME, duty, CHAPTER_TARGET, {})
    asked = cast(JsonObject, data["section"])
    assert (asked["part"], asked["last"]) == (parts[1], True)
    (before,) = cast(list[JsonObject], asked["before"])
    assert (before["title"], before["sum"]) == ("Adjacent pairs", "Neighbors are compared.")
    # The next section goes on from the last step, with the same example.
    assert before["steps"] == ["How does one pass go?", "So when is it sorted?"]
    assert str(before["text"]).startswith("Compare neighbors.\n【How does one pass go?】")
    draft = {**draft, "idx": 1}
    with pytest.raises(InvalidLearning, match="ans30"):
        validate_output(duty, CHAPTER_TARGET, data, draft)
    answer: JsonObject = {"t": "ans30", "text": "Compare and swap."}
    validate_output(duty, CHAPTER_TARGET, data, {**draft, "blocks": [*blocks, answer]})


def _with_figure(source: UUID, **fig: object) -> JsonObject:
    draft = _section(source)
    blocks = cast(list[JsonValue], draft["blocks"])
    return {**draft, "blocks": [*blocks[:2], cast(JsonObject, {"t": "fig", **fig}), *blocks[2:]]}


async def test_the_writer_asks_for_a_diagram_and_it_is_drawn_for_that_place() -> None:
    service, source, _ = await _setup()
    content = service.library.content
    data = await service.prepare(ME, WRITE, CHAPTER_TARGET, {})
    for fig in ({"caption": "One pass"}, {"idea": "Draw it"}, {"visual_id": "somebody-elses"}):
        with pytest.raises(InvalidLearning, match="fig"):
            validate_output(WRITE, CHAPTER_TARGET, data, _with_figure(source, **fig))
    many = _with_figure(source, caption="One pass", idea="Two cards swap")
    figures = [b for b in cast(list[JsonObject], many["blocks"]) if b["t"] == "fig"] * 4
    with pytest.raises(InvalidLearning, match="图解超过"):
        validate_output(WRITE, CHAPTER_TARGET, data, {**many, "blocks": [*figures]})
    draft = _with_figure(source, caption="One pass", idea="Cards 5 3 8: 5 and 3 swap")
    made = await service.write(ME, WRITE, CHAPTER_TARGET, data, draft, "Writer")
    section = await content.get_section(ME, UUID(str(made["draft_id"])))
    (key,) = figures_of(section)
    assert key.startswith("fig-")

    chapter = await content.get_chapter(ME, CHAPTER)
    step = next(s for s in next_of(chapter, [section], [], SPACE) if s.duty == "learning.visual")
    assert (step.section_id, step.figure) == (section.id, key)
    asked: JsonObject = {
        "chapter_id": str(CHAPTER),
        "section_id": str(section.id),
        "figure": key,
    }
    for wrong in ({"figure": "fig-other"}, {"section_id": str(UUID(int=404))}):
        with pytest.raises(LearningNotFound):
            await service.prepare(ME, "learning.visual", SPACE_TARGET, {**asked, **wrong})
    with pytest.raises(LearningNotFound):
        await service.prepare(OTHER, "learning.visual", SPACE_TARGET, asked)
    for bad in ({"figure": key}, {"section_id": str(section.id)}):
        with pytest.raises(InvalidLearning):
            validate_input("learning.visual", SPACE_TARGET, cast(JsonObject, bad))
    todo = await service.prepare(ME, "learning.visual", SPACE_TARGET, asked)
    place = cast(JsonObject, todo["place"])
    assert (place["key"], place["idea"]) == (key, "Cards 5 3 8: 5 and 3 swap")
    assert "〔图：One pass〕" in str(place["text"])
    # Whatever key the bot gives it, it lands where the text has its place.
    nodes = [str(n["id"]) for n in cast(list[JsonObject], todo["nodes"])][:1]
    drawing: JsonObject = {**VISUAL, "key": "mine", "node_ids": [*nodes]}
    drawn = await service.write(ME, "learning.visual", SPACE_TARGET, todo, drawing, "Artist")
    visual = await service.visuals.store.get_visual(ME, UUID(str(drawn["draft_id"])))
    assert (visual.key, visual.status) == (key, "candidate")

    # Written anew, the section may keep its diagram but not borrow one.
    again = await service.prepare(ME, WRITE, CHAPTER_TARGET, {"section_id": str(section.id)})
    kept = _with_figure(source, visual_id=key, caption="One pass", idea="Cards")
    validate_output(WRITE, CHAPTER_TARGET, again, kept)


async def test_tables_and_code_are_blocks_of_their_own() -> None:
    table: JsonObject = {"t": "table", "title": "orders", "head": ["id", "user"]}
    good: list[JsonValue] = [["1", "7"], ["2", ""]]
    code: JsonObject = {"t": "code", "lang": "sql", "text": "SELECT 1;\nSELECT 2;"}
    clean = validate_blocks([{**table, "rows": good}, code, {"t": "step", "text": "Why?"}], set())
    assert clean[0]["rows"] == good and clean[1]["title"] == ""
    text = section_text(Section(UUID(int=1), CHAPTER, 0, "T", clean), {})
    assert "| id | user |\n| --- | --- |\n| 1 | 7 |" in text
    assert "```\nSELECT 1;\nSELECT 2;\n```" in text and "### Why?" in text
    for bad in (
        {**table, "rows": [["1"]]},
        {**table, "rows": []},
        {**table, "rows": [["1", "x" * 81]]},
        {**table, "rows": [["1", f"[[{OUTSIDE}|x]]"]]},
        {**table, "head": ["id"], "rows": [["1"]]},
        {**code, "text": "x\n" * 41},
        {"t": "step", "text": "x" * 41},
    ):
        with pytest.raises(InvalidLearning):
            validate_blocks([bad], set())


async def test_a_diagram_for_a_chapter_shows_its_points() -> None:
    service, _, _ = await _setup()
    asked: JsonObject = {"chapter_id": str(CHAPTER)}
    data = await service.prepare(ME, "learning.visual", SPACE_TARGET, asked)
    assert cast(JsonObject, data["chapter"])["title"] == "Algorithms"
    with pytest.raises(LearningNotFound):
        other: JsonObject = {"space_id": str(OTHER_SPACE)}
        await service.prepare(ME, "learning.visual", other, asked)
    with pytest.raises(InvalidLearning):
        validate_input("learning.write", CHAPTER_TARGET, asked)


async def test_selected_material_and_node_scope_are_not_expandable_by_a_draft() -> None:
    service, source, _ = await _setup()
    duty = "learning.write"
    data = await service.prepare(ME, duty, CHAPTER_TARGET, {"source_ids": []})
    assert data["sources"] == []
    with pytest.raises(InvalidLearning):
        validate_output(duty, CHAPTER_TARGET, data, _section(source))
    link = cast(list[JsonObject], data["links"])[0]
    valid: JsonObject = {"kind": "link", "link_id": link["id"], "quote": "Compare"}

    def linked(cite: JsonObject, text: str = "A statement") -> JsonObject:
        return {
            **CHAPTER_TARGET,
            "idx": 0,
            "title": "Example",
            "blocks": [
                {"t": "p", "s": [{"sid": "s_12", "text": text, "cite": cite}]},
                {"t": "step", "text": "first"},
                {"t": "list", "items": ["one", "two"]},
                {"t": "step", "text": "then"},
                {"t": "note", "text": "careful"},
                {"t": "sum", "text": "both"},
            ],
        }

    validate_output(duty, CHAPTER_TARGET, data, linked(valid))
    with pytest.raises(InvalidLearning):
        validate_output(duty, CHAPTER_TARGET, data, linked(valid, f"[[{OUTSIDE}|external]]"))
    with pytest.raises(InvalidLearning):
        validate_output(duty, CHAPTER_TARGET, data, linked({**valid, "quote": "unrelated"}))
    with pytest.raises(InvalidLearning):
        validate_output(
            duty,
            CHAPTER_TARGET,
            data,
            {**linked(valid), "blocks": [{"t": "sum", "text": "test", "action": "publish"}]},
        )
    with pytest.raises(InvalidLearning):
        validate_input(duty, CHAPTER_TARGET, {"source_ids": [str(source), str(source)]})


_REWRITE = "learning.rewrite"
_WRITER = UUID(int=31)
_PIN: JsonObject = {"bot_id": str(_WRITER), "expected_revision": 1, "block_idx": 1}
_DOMAIN = f"user:{ME.user_id}/domain:learning"


async def _rewrite_setup() -> tuple[LearningDrafts, Section, JsonObject]:
    service, _, _ = await _setup()
    service.marks.store = InMemoryMarkStore(content=service.library.content)
    bots = service.bots = InMemoryBotStore(InMemoryEventLog(FakeClock()))
    await bots.create(
        ME,
        BotDraft(
            _WRITER,
            "writer",
            "Writer",
            "#334455",
            sample_template(),
            projects=(_DOMAIN + "/project:hub",),
        ),
        NOW,
    )
    service.assignments = InMemoryDutyStore({ME.user_id: {_WRITER}})
    await service.assignments.assign(ME, _REWRITE, _WRITER, NOW)
    section = await service.library.write_section(
        ME,
        CHAPTER,
        0,
        "Title",
        [
            {"t": "sum", "text": "Private paragraph"},
            {"t": "note", "text": "Targeted text"},
            {"t": "fig", "visual_id": "figure"},
        ],
        "Writer",
    )
    return service, section, {"section_id": str(section.id)}


def test_rewrite_requires_all_three_fields_and_excludes_sources() -> None:
    target: JsonObject = {"section_id": str(N1)}
    for name in _PIN:
        with pytest.raises(InvalidLearning):
            validate_input(_REWRITE, target, {k: v for k, v in _PIN.items() if k != name})
        with pytest.raises(InvalidLearning):
            validate_input(_REWRITE, target, {**_PIN, name: None})
    invalid: tuple[tuple[str, JsonValue], ...] = (
        ("block_idx", False),
        ("block_idx", -1),
        ("block_idx", "1"),
        ("block_idx", 64),
        ("expected_revision", True),
        ("expected_revision", 0),
        ("bot_id", "not a uuid"),
        ("instruction", "i" * 501),
        ("source_ids", []),
        ("source_ids", [str(N1)]),
    )
    for name, value in invalid:
        with pytest.raises(InvalidLearning):
            validate_input(_REWRITE, target, {**_PIN, name: value})
    with pytest.raises(InvalidLearning):
        validate_input("learning.check", target, _PIN)
    validate_input(_REWRITE, target, {**_PIN, "instruction": "i" * 500})


async def test_rewrite_only_grants_one_block_and_only_writes_a_pending_draft() -> None:
    service, section, target = await _rewrite_setup()
    request: JsonObject = {**_PIN, "instruction": "按我选中的批注改：保留原意"}
    with pytest.raises(LearningNotFound):
        await service.prepare(OTHER, _REWRITE, target, request)
    with pytest.raises(LearningNotFound):
        await service.prepare(ME, _REWRITE, target, {**request, "bot_id": str(OUTSIDE)})
    for idx in [2, 3]:
        with pytest.raises(InvalidLearning):
            await service.prepare(ME, _REWRITE, target, {**request, "block_idx": idx})
    with pytest.raises(LearningConflict):
        await service.prepare(ME, _REWRITE, target, {**request, "expected_revision": 2})
    data = await service.prepare(ME, _REWRITE, target, request)
    assert data["block"] == section.blocks[1]
    assert data["request"] == request and "Private" not in str(data)
    assert not set(data).intersection(
        {"blocks", "sources", "nodes", "feedback", "links", "outline"}
    )
    draft: JsonObject = {**target, "block_idx": 1, "edited": "Improved"}
    for invalid in ({"block_idx": 0}, {"section_id": str(N2)}, {"auto": True}, {"state": "kept"}):
        with pytest.raises(InvalidLearning):
            await service.write(ME, _REWRITE, target, data, {**draft, **invalid}, "Writer")
    assert not await service.marks.store.edits(ME, section.id)
    made = await service.write(ME, _REWRITE, target, data, draft, "Writer")
    row = await service.marks.store.get_edit(ME, UUID(str(made["draft_id"])))
    assert row.state == "pending" and not row.auto and row.source == "agent:Writer"
    assert row.block_idx == 1 and row.section_revision == 1 and row.original == section.blocks[1]
    assert await service.library.content.get_section(ME, section.id) == section


async def test_rewrite_offers_up_to_three_different_versions() -> None:
    service, section, target = await _rewrite_setup()
    data = await service.prepare(ME, _REWRITE, target, _PIN)
    draft: JsonObject = {**target, "block_idx": 1, "edited": "One"}
    options: list[JsonValue] = [{"edited": "Two", "reason": "更短"}, {"edited": "Three"}]
    for bad in (
        [{"edited": "One "}],
        [*options, {"edited": "Four"}],
        [{"edited": "长" * 201}],
        [{"edited": " "}],
    ):
        with pytest.raises(InvalidLearning):
            await service.write(
                ME, _REWRITE, target, data, {**draft, "alternatives": bad}, "Writer"
            )
    await service.write(ME, _REWRITE, target, data, {**draft, "alternatives": options}, "Writer")
    rows = await service.marks.store.edits(ME, section.id)
    assert {(e.edited, e.reason, e.state) for e in rows} == {
        ("One", "", "pending"),
        ("Two", "更短", "pending"),
        ("Three", "", "pending"),
    }


@pytest.mark.parametrize("change", ["unassigned", "paused", "moved", "stale", "final"])
async def test_rewrite_rechecks_ownership_and_revision_before_appending(change: str) -> None:
    service, section, target = await _rewrite_setup()
    data = await service.prepare(ME, _REWRITE, target, _PIN)
    assert service.bots and service.assignments
    if change == "unassigned":
        await service.assignments.assign(ME, _REWRITE, None, NOW)
    elif change == "paused":
        await service.bots.update(ME, _WRITER, BotChanges(status="paused"), 1, NOW)
    elif change == "moved":
        await service.bots.update(
            ME, _WRITER, BotChanges(projects=(_DOMAIN + "-other/project:hub",)), 1, NOW
        )
    elif change == "stale":
        await service.library.write_section(
            ME, CHAPTER, 0, "Other", [{"t": "sum", "text": "Changed"}, section.blocks[1]], "Writer"
        )
    else:
        chapter = await service.library.content.get_chapter(ME, CHAPTER)
        await service.library.content.save_chapter(
            ME, replace(chapter, status="final"), NOW, expected=chapter.version
        )
    with pytest.raises(LearningNotFound if change == "moved" else LearningConflict):
        await service.write(
            ME, _REWRITE, target, data, {**target, "block_idx": 1, "edited": "Improved"}, "Writer"
        )
    assert not await service.marks.store.edits(ME, section.id)


async def test_rewrite_quota_is_per_user_and_not_shared_with_other_duties(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = InMemoryAuthStore()
    clock = FakeClock()
    api = Mock(spec=routes.Duties, clock=clock, db=object())
    keys = KeyRing(SecretBytes(bytes(range(32))), {})
    state = SimpleNamespace(secrets=SimpleNamespace(token_hmac_key=keys))
    request = Request({"type": "http", "app": SimpleNamespace(state=state)})
    monkeypatch.setattr(routes, "PostgresAuthStore", lambda db: auth)
    for _ in range(20):
        await routes._rewrite_quota(request, api, ME, _REWRITE)
    with pytest.raises(MantleError) as exc:
        await routes._rewrite_quota(request, api, ME, _REWRITE)
    assert exc.value.status_code == 429 and exc.value.code == ErrorCode.RATE_LIMITED
    await routes._rewrite_quota(request, api, ME, "learning.check")
    await routes._rewrite_quota(request, api, OTHER, _REWRITE)
    clock.advance(timedelta(minutes=1))
    await routes._rewrite_quota(request, api, ME, _REWRITE)


async def test_a_visual_sent_back_comes_in_as_its_next_version() -> None:
    service, _, _ = await _setup()
    duty, store = "learning.visual", service.visuals.store
    data = await service.prepare(ME, duty, SPACE_TARGET, {})
    made = await service.write(ME, duty, SPACE_TARGET, data, VISUAL, "illustrator")
    key = UUID(str(made["draft_id"]))
    again: JsonObject = {"instruction": "图例写清楚", "previous_id": str(key), "source_ids": []}
    with pytest.raises(LearningConflict):  # Not sent back yet.
        await service.prepare(ME, duty, SPACE_TARGET, again)
    await service.visuals.decide(ME, key, "reject", "图例写清楚", 1)
    with pytest.raises(LearningNotFound):
        await service.prepare(ME, duty, {"space_id": str(OTHER_SPACE)}, again)
    data = await service.prepare(ME, duty, SPACE_TARGET, again)
    assert cast(JsonObject, data["previous"])["title"] == VISUAL["title"]
    better = {**VISUAL, "title": "clearer"}
    redone = await service.write(ME, duty, SPACE_TARGET, data, better, "illustrator")
    # One never approved is redone in place.
    assert redone["draft_id"] == str(key)
    saved = await store.get_visual(ME, key)
    assert (saved.status, saved.title, saved.replaces) == ("candidate", "clearer", None)
    approved = await service.visuals.decide(ME, key, "approve", "", saved.version)
    # An approved one stays in use until its next version is approved.
    data = await service.prepare(ME, duty, SPACE_TARGET, again)
    best = {**VISUAL, "title": "best"}
    made = await service.write(ME, duty, SPACE_TARGET, data, best, "illustrator")
    new = await store.get_visual(ME, UUID(str(made["draft_id"])))
    assert new.id != key and (new.status, new.replaces) == ("candidate", key)
    assert await store.get_visual(ME, key) == approved
    final = await service.visuals.decide(ME, new.id, "approve", "", new.version)
    assert (final.id, final.key, final.title) == (key, approved.key, "best")
    with pytest.raises(LearningNotFound):
        await store.get_visual(ME, new.id)


async def test_an_approved_question_retires_only_when_its_next_version_is_in() -> None:
    service, _, _ = await _setup()
    duty, store = "learning.questions", service.exams.store
    question: JsonObject = {
        "book_id": str(BOOK),
        "chapter_idx": 0,
        "type": "single",
        "body": {"q": "Pick", "options": ["A", "B"]},
        "answer": {"index": 0},
    }
    data = await service.prepare(ME, duty, CHAPTER_TARGET, {})
    made = await service.write(ME, duty, CHAPTER_TARGET, data, question, "examiner")
    old = UUID(str(made["draft_id"]))
    await service.exams.set_status(ME, old, True, 1)
    again: JsonObject = {"instruction": "选项太短", "previous_id": str(old), "source_ids": []}
    data = await service.prepare(ME, duty, CHAPTER_TARGET, again)
    assert cast(JsonObject, data["previous"])["answer"] == {"index": 0}
    made = await service.write(ME, duty, CHAPTER_TARGET, data, question, "examiner")
    new = UUID(str(made["draft_id"]))
    assert (await store.get_question(ME, old)).status == "approved"
    await service.exams.set_status(ME, new, True, 1)
    assert (await store.get_question(ME, old)).status == "retired"
    assert (await store.get_question(ME, new)).status == "approved"


async def test_feedback_on_a_section_may_change_other_blocks_too() -> None:
    service, section, target = await _rewrite_setup()
    request: JsonObject = {"instruction": "全文都短一点", "source_ids": []}
    data = await service.prepare(ME, _REWRITE, target, request)
    draft: JsonObject = {**target, "block_idx": 1, "edited": "One"}
    with pytest.raises(InvalidLearning):  # The main block has its own fields.
        others: list[JsonValue] = [{"block_idx": 1, "edited": "Again"}]
        await service.write(ME, _REWRITE, target, data, {**draft, "others": others}, "Writer")
    others = [{"block_idx": 0, "edited": "Zero", "reason": "同一处"}]
    await service.write(ME, _REWRITE, target, data, {**draft, "others": others}, "Writer")
    rows = await service.marks.store.edits(ME, section.id)
    assert {(e.block_idx, e.edited, e.state) for e in rows} == {
        (0, "Zero", "pending"),
        (1, "One", "pending"),
    }


WRITE = "learning.write"


async def test_a_long_paragraph_is_measured_sentence_by_sentence() -> None:
    """The editor takes eight sentences of 300 characters; a bot's draft gets the same room."""
    service, source, _ = await _setup()
    made = await service.library.write_section(
        ME, CHAPTER, 0, "T", cast(list[JsonObject], _section(source)["blocks"]), "Writer"
    )
    target: JsonObject = {"section_id": str(made.id)}
    data = await service.prepare(ME, _REWRITE, target, {"instruction": "写细", "source_ids": []})
    line = "长" * 300
    for edited, good in (
        ("\n".join([line] * 3), True),
        (line + "长", False),
        ("\n".join(["短"] * 9), False),
        ("一\n\n二", False),
    ):
        draft: JsonObject = {**target, "block_idx": 0, "edited": edited}
        if good:
            validate_output(_REWRITE, target, data, draft)
        else:
            with pytest.raises(InvalidLearning):
                validate_output(_REWRITE, target, data, draft)


def test_only_a_change_the_owner_sent_back_carries_a_letter() -> None:
    key = str(N1)
    for duty in ("learning.rewrite", "learning.visual", "learning.questions"):
        subject: JsonObject = {DUTIES[duty].subject_key: key}
        assert validate_input(duty, subject, {"letter": "改" * 40_000}).letter
        with pytest.raises(InvalidLearning):
            validate_input(duty, subject, {"letter": "改" * 40_001})
        assert "request.letter" in DUTIES[duty].instruction
    with pytest.raises(InvalidLearning):
        validate_input("learning.write", {"chapter_id": key}, {"letter": "改"})
    with pytest.raises(InvalidLearning):
        validate_input("learning.rewrite", {"section_id": key}, {"letter": "改", **_PIN})


def _found(**change: object) -> dict[str, object]:
    return {
        "key": "w1",
        "title": "Docs",
        "url": "https://example.org/sort",
        "excerpt": "Swap adjacent pairs until sorted.",
        **change,
    }


def _searched(*found: dict[str, object], cite: str = "w1") -> JsonObject:
    section = _section(SPACE)
    sentence = cast(Any, section)["blocks"][0]["s"][0]
    sentence["cite"] = {"kind": "source", "source_id": cite, "quote": "adjacent pairs"}
    return {**section, "found": cast(JsonValue, list(found))}


async def test_a_writer_that_searched_brings_only_the_sources_it_cites() -> None:
    drafts, _, _ = await _setup()
    data = await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {})
    assert data["web"] is True
    unused = _found(key="w2", title="Unused", url="https://example.org/unused")
    output = _searched(_found(), unused)
    # A material that arrives while the bot writes must not throw its work away.
    after = NOW + timedelta(minutes=5)
    late = await Sources(drafts.library.web, lambda: UUID(int=5000), lambda: after).add(
        ME, "Late", "Something new", space_id=SPACE
    )
    with pytest.raises(LearningConflict):
        await drafts.write(ME, WRITE, CHAPTER_TARGET, data, output, "Claude")
    saved = await drafts.write(ME, WRITE, CHAPTER_TARGET, data, output, "Claude", asked_at=NOW)
    section = await drafts.library.content.get_section(ME, UUID(str(saved["draft_id"])))
    cite = cast(Any, section.blocks)[0]["s"][0]["cite"]
    kept = await drafts.library.web.get_source(ME, UUID(cite["source_id"]))
    assert (kept.kind, kept.url, kept.space_id) == ("web", "https://example.org/sort", SPACE)
    assert kept.text == "Swap adjacent pairs until sorted."
    titles = {s.title for s in await drafts.library.web.sources(ME, SPACE)}
    assert titles == {"Lecture", "Late", "Docs"} and late.title in titles
    # Checking and the next section start from what the text cites.
    for duty, target in (
        ("learning.check", {"section_id": str(section.id)}),
        (WRITE, CHAPTER_TARGET),
    ):
        again = await drafts.prepare(ME, duty, cast(JsonObject, target), {})
        assert cast(Any, again)["sources"][0]["id"] == str(kept.id)


@pytest.mark.parametrize(
    "found",
    [
        [],
        [_found(key="other")],
        [_found(excerpt="Nothing of the kind.")],
        [_found(excerpt="")],
        [_found(url="ftp://example.org/x")],
        [_found(url="")],
        [_found(source_id=str(SPACE))],
        [_found(paper_id=str(SPACE), anchors=["s-1"])],
        [_found(), _found()],
        [_found(key=f"w{i}") for i in range(1, 6)],
    ],
)
async def test_a_found_source_must_say_what_is_quoted(found: list[dict[str, object]]) -> None:
    drafts, _, _ = await _setup()
    data = await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {})
    with pytest.raises(InvalidLearning):
        await drafts.write(ME, WRITE, CHAPTER_TARGET, data, _searched(*found), "Claude")
    assert not await drafts.library.content.sections(ME, CHAPTER)
    assert len(await drafts.library.web.sources(ME, SPACE)) == 1


async def test_a_paper_passage_is_read_by_the_server_and_other_papers_are_refused() -> None:
    from test_learning_plans import PAPER, PAPERS

    drafts, _, _ = await _setup()
    drafts.papers = PAPERS
    data = await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {})
    paper = _found(url="", paper_id=str(PAPER), anchors=["s-1"], excerpt="adjacent pairs, made up")
    # The agent's own copy of the passage never counts.
    with pytest.raises(InvalidLearning):
        await drafts.write(ME, WRITE, CHAPTER_TARGET, data, _searched(paper), "Claude")
    output = _searched(paper)
    cast(Any, output)["blocks"][0]["s"][0]["cite"]["quote"] = "Repeating history"
    with pytest.raises(InvalidLearning):  # Not in the copy it handed in either.
        validate_output(WRITE, CHAPTER_TARGET, data, output)
    cast(Any, output)["found"][0]["excerpt"] = ""
    saved = await drafts.write(ME, WRITE, CHAPTER_TARGET, data, output, "Claude")
    assert saved["draft_id"]
    (kept,) = [s for s in await drafts.library.web.sources(ME, SPACE) if s.kind == "paper"]
    full = await drafts.library.web.get_source(ME, kept.id)
    assert full.text == "Repeating history on restart."


async def test_a_space_with_research_copies_is_written_without_the_web() -> None:
    drafts, own, _ = await _setup()
    web = drafts.library.web
    before = await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {})
    held = Source(UUID(int=77), "Lab", "research", "adjacent pairs", "f" * 64, OTHER_SPACE)
    await web.add_source(ME, held, NOW)
    assert await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {}) == before
    # A link of this chapter that was drawn from that copy counts as well.
    evidence = (Evidence("adjacent pairs", held.id),)
    await web.save_link(ME, Link(UUID(int=78), N1, N2, "cause", evidence=evidence), NOW)
    data = await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {})
    assert "web" not in data
    with pytest.raises(InvalidLearning, match="found"):
        await drafts.write(ME, WRITE, CHAPTER_TARGET, data, _searched(_found()), "Claude")
    assert (await drafts.write(ME, WRITE, CHAPTER_TARGET, data, _section(own), "Claude"))[
        "draft_id"
    ]


async def test_a_wrong_quote_names_its_sentence() -> None:
    drafts, own, _ = await _setup()
    data = await drafts.prepare(ME, WRITE, CHAPTER_TARGET, {})
    for quote in ("not there", "x" * 121):
        section = _section(own)
        cast(Any, section)["blocks"][0]["s"][0]["cite"] = {
            "kind": "source",
            "source_id": str(own),
            "quote": quote,
        }
        with pytest.raises(InvalidLearning, match=r"^s_ab\.quote$"):
            validate_output(WRITE, CHAPTER_TARGET, data, section)
    assert "120" in DUTIES[WRITE].instruction
