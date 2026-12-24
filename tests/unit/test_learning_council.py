"""Sections, visuals and questions before a review council, and back to their writer (0018 §7)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.gateway.learning_reviews import LearningDesk
from mantle.gateway.routes.duties import Duties, SendBack
from mantle.learning.reading import question_text, section_text, visual_text
from mantle.review import opinions
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound, DutyTask
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.learning_content_protocol import Section
from mantle.substrate.learning_exam_protocol import Question
from mantle.substrate.learning_marks_fakes import InMemoryMarkStore
from mantle.substrate.learning_protocol import LearningConflict, LearningNotFound
from mantle.substrate.learning_visuals_protocol import Visual
from mantle.substrate.reviews_protocol import InvalidReview, SubjectKind
from tests.unit.test_learning_duties import (
    BOOK,
    CHAPTER,
    CHAPTER_TARGET,
    ME,
    N1,
    NOW,
    OTHER,
    SPACE,
    SPACE_TARGET,
    VISUAL,
    WRITE,
    _section,
    _setup,
)

WRITER, EDITOR = UUID(int=41), UUID(int=42)
QUESTION: JsonObject = {
    "book_id": str(BOOK),
    "chapter_idx": 0,
    "type": "single",
    "body": {"q": "Which pair is compared?", "options": ["neighbours", "ends"]},
    "answer": {"index": 0},
    "hints": ["Look next to it"],
    "explain": "Bubble sort walks along the row.",
}


def found(text: str, *quotes: str) -> list[str]:
    """What stays of these quotes once the server has looked for them in the text."""
    raw: JsonObject = {
        "opinions": [
            {"quote": q, "problem": "p", "suggestion": "s", "importance": 1} for q in quotes
        ]
    }
    return [str(row["quote"]) for row in opinions.read({"content": text}, raw)]


def test_a_section_reads_as_text_with_the_basis_of_each_sentence() -> None:
    key = str(N1)
    blocks: tuple[JsonObject, ...] = (
        {
            "t": "p",
            "s": [
                {
                    "sid": "s_a",
                    "text": f"比较[[{key}|相邻元素]]。",
                    "cite": {"kind": "source", "source_id": "one", "quote": "adjacent pairs"},
                },
                {"sid": "s_b", "text": "一共两次。", "cite": {"kind": "calc", "expr": "3-1"}},
                {"sid": "s_c", "text": "很快。", "cite": {"kind": "unsourced"}},
                {
                    "sid": "s_d",
                    "text": "改过的。",
                    "cite": {"kind": "edited", "orig_cite": {"kind": "link", "quote": "先后"}},
                },
            ],
        },
        {"t": "sum", "text": "只看邻居"},
        {"t": "note", "text": "别越界"},
        {"t": "ans30", "text": "三十秒"},
        {"t": "list", "items": ["甲", "乙"]},
        {"t": "flow", "title": "一趟", "steps": [["比较", "左右"], ["交换", ""]]},
        {
            "t": "cmp",
            "title": "两种走法",
            "start": "无序",
            "a": {"h": "冒泡", "steps": ["比邻"], "end": "有序"},
            "b": {"h": "选择", "steps": ["找最小"], "end": "有序"},
        },
        {"t": "fig", "visual_id": "v", "caption": "一趟的样子"},
    )
    text = section_text(Section(N1, CHAPTER, 0, "冒泡排序", blocks), {"one": "讲义"})
    for part in (
        "# 冒泡排序",
        "比较相邻元素。\n一共两次。",
        "> 第 1 句：《讲义》「adjacent pairs」",
        "> 第 2 句：计算 3-1",
        "> 第 3 句：没有出处",
        "> 第 4 句：用户改过，原来的出处：知识点之间的联系「先后」",
        "**易错**\n别越界",
        "2. 乙",
        "1. 比较：左右\n2. 交换",
        "冒泡：比邻 → 有序",
        "**图解**：一趟的样子",
    ):
        assert part in text
    assert "[[" not in text
    # A quote over two sentences is found, and so is one from a block that is not a paragraph.
    assert found(text, "比较相邻元素。一共两次。", "找最小", "没写过的") == [
        "比较相邻元素。\n一共两次。",
        "找最小",
    ]


def test_a_visual_reads_as_its_explanation_and_what_is_drawn() -> None:
    spec: JsonObject = {
        "components": [{"id": "x", "type": "box", "text": "第一格"}],
        "steps": [{"say": "先看左边", "show": ["x"]}],
        "params": [{"name": "n"}],
    }
    about: JsonObject = {
        "what": "一趟冒泡",
        "legend": [["q", "正在比较"]],
        "steps": ["左边比右边大就换"],
        "myths": ["一趟就排好", "不用比较"],
        "remember": "大的往后走",
        "quiz": {"q": "几趟？", "a": "n-1"},
    }
    text = visual_text(Visual(N1, SPACE, "k", "冒泡", "flow", spec, about))
    for part in (
        "1. 先看左边——左边比右边大就换",
        "- q：正在比较",
        "2. 不用比较",
        "问：几趟？\n答：n-1",
        '{"id": "x", "type": "box", "text": "第一格"}\n{"say": "先看左边", "show": ["x"]}',
        '{"params": [{"name": "n"}]}',
    ):
        assert part in text


@pytest.mark.parametrize(
    ("kind", "body", "answer", "parts"),
    [
        ("single", {"options": ["甲", "乙"]}, {"index": 1}, ["- A. 甲", "标准答案\n\nB. 乙"]),
        ("multi", {"options": ["甲", "乙"]}, {"indices": [0, 1]}, ["A. 甲\nB. 乙"]),
        ("tf", {"statement": "对吗", "reasons": ["因"]}, {"value": False, "reason": 0}, ["不对，理由 A. 因"]),
        ("order", {"items": ["甲", "乙"]}, {"order": [1, 0]}, ["乙 → 甲"]),
        ("blank", {"text": "填 {{0}}"}, [{"accept": ["甲"]}], ["填 {{0}}", '[{"accept": ["甲"]}]']),
        ("short", {"points": [{"text": "要点"}]}, None, ['{"points": [{"text": "要点"}]}']),
        (
            "case",
            {
                "scenario": "背景",
                "subs": [
                    {"type": "single", "q": "一", "options": ["甲", "乙"], "explain": "因为"},
                    {"type": "short", "q": "二"},
                ],
            },
            [{"index": 0}, None],
            ["背景", "## 第 1 小题", "### 标准答案\n\nA. 甲", "### 解析\n\n因为", "**简答** 二"],
        ),
    ],
)  # fmt: skip
def test_a_question_reads_with_its_answer(
    kind: str, body: JsonObject, answer: JsonValue, parts: list[str]
) -> None:
    question = Question(
        N1, BOOK, 0, None, kind, {"q": "题干", **body}, answer, ("提示一",), "解析在此"
    )
    text = question_text(question)
    for part in ("题干", "解析在此", "1. 提示一", *parts):
        assert part in text


class Desk:
    """The real services over fake stores. ``work`` only counts what joined the transaction."""

    async def open(self) -> "Desk":
        self.learning, self.source, _ = await _setup()
        clock, ids = FakeClock(NOW), iter(range(5000, 9000))
        self.duties = duties = Duties.__new__(Duties)
        duties.clock, duties.ids = clock, lambda: UUID(int=next(ids))
        duties.learning = cast(Any, self.learning)
        duties.tasks = cast(Any, InMemoryDutyStore({ME.user_id: {WRITER, EDITOR}}))
        duties.bots = cast(Any, InMemoryBotStore(InMemoryEventLog(clock)))
        for key, slug in ((WRITER, "writer"), (EDITOR, "editor")):
            draft = BotDraft(key, slug, slug, "#334455", sample_template())
            await duties.bots.create(ME, draft, NOW)
        self.desk = LearningDesk(duties)
        return self

    async def make(
        self, duty: str, subject: JsonObject, output: JsonObject, asked: str = ""
    ) -> UUID:
        """As the worker does it: a task, its lease, the checked draft."""
        request: JsonObject = {"instruction": asked, "source_ids": [str(self.source)]}
        tasks, now = self.duties.tasks, self.duties.clock.now()
        await tasks.assign(ME, duty, WRITER, now, only_if_empty=True)
        data = await self.learning.prepare(ME, duty, subject, request)
        task = DutyTask(self.duties.ids(), WRITER, duty, subject, data, now)
        await tasks.create(ME, task)
        lease = self.duties.ids()
        await tasks.claim(ME, task.id, lease, now)
        result = await self.learning.write(ME, duty, subject, data, output, "writer")
        await tasks.finish(ME, task.id, lease, "done", result, now)
        return UUID(str(result["draft_id"]))


@pytest.fixture
async def bench() -> Desk:
    return await Desk().open()


async def section(b: Desk) -> UUID:
    return await b.make(WRITE, CHAPTER_TARGET, _section(b.source), "举一个例子")


async def visual(b: Desk) -> UUID:
    return await b.make("learning.visual", SPACE_TARGET, VISUAL, "画一趟")


async def question(b: Desk) -> UUID:
    return await b.make("learning.questions", CHAPTER_TARGET, QUESTION, "考比较")


WORK = cast(Any, SimpleNamespace())
Make = Callable[[Desk], Any]


@pytest.mark.parametrize(
    ("kind", "make", "duty", "words", "asked"),
    [
        ("learning_section", section, "learning.rewrite", "Compare neighbors.", "举一个例子"),
        ("learning_visual", visual, "learning.visual", "## 画面数据", "画一趟"),
        ("learning_question", question, "learning.questions", "A. neighbours", "考比较"),
    ],
)
async def test_what_was_ticked_goes_to_whoever_changes_it(
    bench: Desk, kind: SubjectKind, make: Make, duty: str, words: str, asked: str
) -> None:
    key = await make(bench)
    subject = await bench.desk.subject(ME, kind, key)
    assert words in subject.content and subject.scope_id.endswith("domain:learning/project:hub")
    assert (subject.author_bot_id, subject.version) == (WRITER, 1)
    assert "当时的要求：" + asked in subject.purpose
    with pytest.raises(LearningNotFound):
        await bench.desk.subject(OTHER, kind, key)
    letter = "1. 原文「…」\n问题：太短\n改法：" + "写清楚" * 400
    tasks = bench.duties.tasks
    before = set(cast(Any, tasks)._tasks)
    send = await bench.desk.send_back(ME, subject, letter)
    assert set(cast(Any, tasks)._tasks) == before  # Nothing yet: it waits for the adoption.
    task = await send(WORK)
    assert (task.duty, task.bot_id, task.status) == (duty, WRITER, "queued")
    assert cast(JsonObject, task.input["request"])["letter"] == letter
    # The writer gets the materials too, to check what the opinions doubt.
    assert [s["id"] for s in cast(list[JsonObject], task.input["sources"])] == [str(bench.source)]
    if kind == "learning_section":
        # It stays as it is; the suggestions come beside it.
        assert (await bench.desk.subject(ME, kind, key)).version == 1
        return
    with pytest.raises(LearningConflict):  # Dropped, until its next version is in.
        await bench.desk.subject(ME, kind, key)
    result = await bench.learning.write(
        ME, duty, task.subject, task.input, VISUAL if "visual" in kind else QUESTION, "writer"
    )
    again = await bench.desk.subject(ME, kind, UUID(str(result["draft_id"])))
    assert again.content == subject.content


async def test_an_assigned_bot_changes_it_and_without_one_the_owner_is_told(bench: Desk) -> None:
    key = await section(bench)
    await bench.duties.tasks.assign(ME, "learning.rewrite", EDITOR, NOW)
    subject = await bench.desk.subject(ME, "learning_section", key)
    assert (subject.author_bot_id, subject.writer_bot_id) == (WRITER, EDITOR)
    task = await (await bench.desk.send_back(ME, subject, "改"))(WORK)
    assert task.bot_id == EDITOR
    written = await bench.learning.library.write_section(
        ME, CHAPTER, 1, "By hand", [{"t": "sum", "text": "mine"}], "me"
    )
    await bench.duties.tasks.assign(ME, "learning.rewrite", None, NOW)
    subject = await bench.desk.subject(ME, "learning_section", written.id)
    assert (subject.author_bot_id, subject.writer_bot_id) == (None, None)
    with pytest.raises(MantleError) as nobody:
        await bench.desk.send_back(ME, subject, "改")
    assert nobody.value.status_code == 422 and "分工" in str(nobody.value.details)


async def test_reading_a_section_does_not_make_the_opinions_old_but_a_change_does(
    bench: Desk,
) -> None:
    key = await section(bench)
    library = bench.learning.library
    before = await bench.desk.subject(ME, "learning_section", key)
    await library.mark_read(ME, key)
    read = await library.content.get_section(ME, key)
    await library.review(ME, key, "ok", "", read.version)
    assert (await bench.desk.subject(ME, "learning_section", key)).version == before.version
    now = await library.content.get_section(ME, key)
    changed = replace(now, blocks=({"t": "sum", "text": "new"},))
    await library.content.save_section(ME, changed, NOW, expected=now.version)
    assert (await bench.desk.subject(ME, "learning_section", key)).version == before.version + 1
    with pytest.raises(LearningConflict):
        await bench.desk.send_back(ME, before, "改")


async def test_final_chapters_and_questions_in_use_are_closed(bench: Desk) -> None:
    key, asked = await section(bench), await question(bench)
    await bench.learning.exams.set_status(ME, asked, True, 1)
    with pytest.raises(LearningConflict):
        await bench.desk.subject(ME, "learning_question", asked)
    content = bench.learning.library.content
    chapter = await content.get_chapter(ME, CHAPTER)
    await content.save_chapter(ME, replace(chapter, status="final"), NOW, expected=chapter.version)
    with pytest.raises(LearningConflict):
        await bench.desk.subject(ME, "learning_section", key)
    with pytest.raises(InvalidReview):
        await bench.desk.subject(ME, "research_draft", key)


async def test_an_approved_visual_stays_in_use_while_it_is_redrawn(bench: Desk) -> None:
    key = await visual(bench)
    await bench.learning.visuals.decide(ME, key, "approve", "", 1)
    subject = await bench.desk.subject(ME, "learning_visual", key)
    await (await bench.desk.send_back(ME, subject, "图例写清楚"))(WORK)
    assert (await bench.learning.visuals.store.get_visual(ME, key)).status == "approved"
    with pytest.raises(LearningConflict):
        await bench.duties.returned(ME, "visual", key, 1, WRITER, {"letter": "旧的"})


def test_the_words_of_one_note_stay_short() -> None:
    with pytest.raises(ValueError, match="note"):
        SendBack(note="x" * 501, version=1)


async def test_suggestions_are_compared_before_the_owner_decides(bench: Desk) -> None:
    key, marks = await section(bench), bench.learning.marks
    marks.store = InMemoryMarkStore(content=bench.learning.library.content)
    assert await bench.desk.suggested(ME, key, NOW) is None
    before = await bench.desk.subject(ME, "learning_section", key)
    edit = await marks.suggest(ME, key, 0, "Look at neighbors first.", source="agent:writer")
    text = await bench.desk.suggested(ME, key, NOW)
    assert text is not None and "Look at neighbors first." in text and text != before.content
    # What the owner asked for by other ways before is not the answer to this council.
    assert await bench.desk.suggested(ME, key, NOW + timedelta(days=1)) is None
    await marks.decide(ME, edit.id, "keep", expected_revision=1)
    assert await bench.desk.suggested(ME, key, NOW) is None
    assert (await bench.desk.subject(ME, "learning_section", key)).content == text


async def test_a_failed_change_is_asked_for_again_in_the_same_words(bench: Desk) -> None:
    key = await visual(bench)
    subject = await bench.desk.subject(ME, "learning_visual", key)
    task = await (await bench.desk.send_back(ME, subject, "写清楚"))(WORK)
    duties, now = bench.duties, bench.duties.clock.now()
    with pytest.raises(DutyConflict):
        await duties.again(ME, task.id)
    lease = duties.ids()
    await duties.tasks.claim(ME, task.id, lease, now)
    await duties.tasks.finish(ME, task.id, lease, "failed", None, now)
    with pytest.raises(DutyNotFound):
        await duties.again(OTHER, task.id)
    again = await (await duties.again(ME, task.id))(WORK)
    assert again.id != task.id and (again.input, again.bot_id) == (task.input, task.bot_id)
