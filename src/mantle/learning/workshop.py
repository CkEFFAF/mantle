"""How far a book is on its way from materials to checked chapters (0009 §4, m31 §4.3).

One chapter is written section by section, one section per part of its outline. The writer marks
where a diagram helps, and each one is drawn as soon as its section is there. Once the last section
is written, they are checked and the chapter gets a question, and a diagram if it has none. Voice lessons are
made when the reader asks for them, so they never count as missing.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.substrate.duties_protocol import PLAN, REWRITE, DutyTask
from mantle.substrate.learning_content_protocol import Chapter, Section

OUTLINE, WRITE, CHECK, VISUAL, QUESTIONS, VOICE = (
    "learning.outline",
    "learning.write",
    "learning.check",
    "learning.visual",
    "learning.questions",
    "learning.voice",
)
MOST_SECTIONS = 20
OPEN = ("queued", "running", "waiting")
type StepState = Literal["idle", "queued", "running", "waiting", "approve", "failed", "done"]


def parts_of(chapter: Chapter) -> list[JsonObject]:
    parts = chapter.outline.get("parts")
    return [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []


def planned(chapter: Chapter, sections: Sequence[Section]) -> int:
    """How many sections the chapter has once it is written."""
    if chapter.status == "final":
        return len(sections)
    return min(max(len(parts_of(chapter)), len(sections), 1), MOST_SECTIONS)


def section_of(chapter: Chapter, before: Sequence[Section], idx: int) -> JsonObject:
    """What the writer is told about the one section it writes now."""
    parts = parts_of(chapter)
    return {
        "part": parts[idx] if idx < len(parts) else None,
        "number": idx + 1,
        "of": max(len(parts), idx + 1),
        "last": idx + 1 >= len(parts),
        "before": [
            {
                "title": s.title,
                "sum": next((str(b["text"]) for b in s.blocks if b.get("t") == "sum"), ""),
                "steps": [b["text"] for b in s.blocks if b.get("t") == "step"],
                # Only the one right before, so the example and the thread go on.
                **({"text": words_of(s)[:4000]} if s.idx == idx - 1 else {}),
            }
            for s in sorted(before, key=lambda s: s.idx)
            if s.idx < idx
        ],
    }


def _plain(block: JsonObject) -> str:
    """The words of a block, for the bot that writes or draws what comes after it."""
    kind = block.get("t")
    if kind == "p":
        rows = block.get("s")
        return (
            "".join(str(s.get("text", "")) for s in rows if isinstance(s, dict))
            if (isinstance(rows, list))
            else ""
        )
    if kind == "step":
        return f"【{block.get('text')}】"
    if kind == "fig":
        return f"〔图：{block.get('caption')}〕"
    if kind in ("sum", "note", "ans30"):
        return str(block.get("text", ""))
    return json.dumps({k: v for k, v in block.items() if k != "t"}, ensure_ascii=False)


def words_of(section: Section) -> str:
    return "\n".join(_plain(block) for block in section.blocks)


def figures_of(section: Section) -> list[str]:
    """The keys of the diagrams its text has a place for."""
    return [str(b["visual_id"]) for b in section.blocks if b.get("t") == "fig" and b.get("idea")]


def place_of(section: Section, key: str) -> JsonObject | None:
    """What whoever draws the diagram is told about where it goes."""
    for block in section.blocks:
        if block.get("t") == "fig" and block.get("visual_id") == key and block.get("idea"):
            return {
                "key": key,
                "caption": block.get("caption", ""),
                "idea": block["idea"],
                "section": section.title,
                "text": words_of(section)[:6000],
            }
    return None


def figure_of(task: DutyTask) -> str | None:
    asked = task.input.get("request")
    key = asked.get("figure") if isinstance(asked, dict) else None
    return str(key) if key else None


def for_chapter(task: DutyTask) -> str | None:
    asked = task.input.get("request")
    own = asked.get("chapter_id") if isinstance(asked, dict) else None
    return str(task.subject.get("chapter_id") or own or "") or None


def anew(task: DutyTask) -> str | None:
    """The section this task writes anew."""
    asked = task.input.get("request")
    key = asked.get("section_id") if isinstance(asked, dict) else None
    return str(key) if key else None


def checks_of(tasks: Iterable[DutyTask]) -> dict[str, DutyTask]:
    """By section, the newest check of the text it has now. ``tasks`` come newest first."""
    found: dict[str, DutyTask] = {}
    rows = list(tasks)
    for task in rows:
        if task.duty == CHECK and task.status in (*OPEN, "done"):
            found.setdefault(str(task.subject.get("section_id")), task)
    for task in rows:
        if task.duty == WRITE and task.status == "done" and (key := anew(task)):
            check = found.get(key)
            if check is not None and check.created_at < task.created_at:
                del found[key]
    return found


@dataclass(frozen=True, slots=True)
class Next:
    duty: str
    target: UUID
    chapter_id: UUID | None = None
    """For a diagram, whose target is the space."""
    section_id: UUID | None = None
    figure: str | None = None
    """The place in that section it fills."""


def next_of(
    chapter: Chapter, sections: Sequence[Section], tasks: Sequence[DutyTask], space_id: UUID
) -> list[Next]:
    """What can start now for this chapter. Asking again while it runs gives nothing."""
    if chapter.status == "final":
        return []
    kept = [t for t in tasks if t.status in OPEN or t.status == "done"]
    mine = [t for t in kept if for_chapter(t) == str(chapter.id)]
    if chapter.status == "outline":
        # With an outline it is the owner's turn.
        started = parts_of(chapter) or any(t.duty == OUTLINE and t.status in OPEN for t in mine)
        return [] if started else [Next(OUTLINE, chapter.id)]
    if any(t.duty == WRITE and t.status in OPEN for t in mine):
        return []
    drawn = {figure_of(t) for t in mine if t.duty == VISUAL}
    figures = [
        Next(VISUAL, space_id, chapter.id, s.id, key)
        for s in sections
        for key in figures_of(s)
        if key not in drawn
    ]
    if len(sections) < planned(chapter, sections):
        # One that failed waits until the writing is done, so it is not tried after every section.
        tried = {figure_of(t) for t in tasks if t.duty == VISUAL}
        return [Next(WRITE, chapter.id), *(f for f in figures if f.figure not in tried)]
    checked = checks_of(kept)
    steps = [Next(CHECK, s.id) for s in sections if str(s.id) not in checked]
    steps += figures
    if not any(figures_of(s) for s in sections) and not drawn:
        steps.append(Next(VISUAL, space_id, chapter.id))
    if not any(t.duty == QUESTIONS for t in mine):
        steps.append(Next(QUESTIONS, chapter.id))
    return steps


def note_of(issues: Sequence[JsonObject]) -> str:
    """What a check found, as the change the writer is asked to make."""
    return "\n".join(
        f"{n}. 原句：「{i['quote']}」\n   问题：{i['why']}"
        + (f"\n   建议：{i['suggestion']}" if i.get("suggestion") else "")
        for n, i in enumerate(issues, 1)
    )


def issues_of(task: DutyTask) -> list[JsonObject]:
    result = (task.output or {}).get("result")
    found = result.get("issues") if isinstance(result, dict) else None
    return [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []


@dataclass(frozen=True, slots=True)
class Step:
    role: str
    state: StepState
    done: int = 0
    total: int = 0
    now: tuple[str, ...] = ()
    """What is worked on, in words."""
    since: datetime | None = None


@dataclass(frozen=True, slots=True)
class Entry:
    """One line of the record: which task, about which section, and what came of it."""

    task: DutyTask
    text: str
    chapter: Chapter | None = None
    section: Section | None = None


@dataclass(frozen=True, slots=True)
class Progress:
    percent: int
    working: bool
    steps: tuple[Step, ...]
    log: tuple[Entry, ...]


_KINDS = (
    ("cmp", "对比"),
    ("flow", "流程"),
    ("list", "列表"),
    ("table", "表格"),
    ("code", "代码"),
    ("fig", "图解"),
    ("ans30", "面试回答"),
)


def _wrote(section: Section) -> str:
    kinds = [str(b.get("t")) for b in section.blocks]
    steps = [f"分 {kinds.count('step')} 步讲"] if "step" in kinds else []
    parts = steps + [f"{kinds.count('p')} 段"] if "p" in kinds else []
    return "、".join([*parts, *(f"{kinds.count(k)} 个{name}" for k, name in _KINDS if k in kinds)])


def _title(result: JsonObject) -> str:
    title = result.get("title")
    return f"「{title}」" if isinstance(title, str) and title else ""


def _told(task: DutyTask, section: Section | None) -> str:
    """What the bot did, in a sentence. Never the draft itself."""
    raw = (task.output or {}).get("result")
    result: JsonObject = raw if isinstance(raw, dict) else {}
    if task.duty == WRITE:
        return f"写好「{section.title}」：{_wrote(section)}" if section else f"写好{_title(result)}"
    if task.duty == OUTLINE:
        parts = result.get("parts")
        return f"拟好大纲，分 {len(parts) if isinstance(parts, list) else 0} 节"
    if task.duty == CHECK:
        found = len(issues_of(task))
        return f"核对完，{found} 处需要改" if found else "核对完，没有发现问题"
    if task.duty == VISUAL:
        return f"画好图解{_title(result)}"
    if task.duty == QUESTIONS:
        return "出好一道题"
    if task.duty == VOICE:
        return "写好讲解稿"
    if task.duty == PLAN:
        sources = result.get("sources")
        return f"找到 {len(sources)} 份资料，拟好方案" if isinstance(sources, list) else "拟好方案"
    if task.duty == REWRITE:
        return "改好了，等你在阅读里确认"
    return "完成"


def _state(tasks: Sequence[DutyTask], done: int, total: int) -> StepState:
    for state in OPEN[1:] + OPEN[:1]:
        if any(t.status == state for t in tasks):
            return cast(StepState, state)
    if total and done >= total:
        return "done"
    newest: dict[tuple[str, str | None], DutyTask] = {}
    for task in tasks:  # Newest first: a second try that worked hides the first.
        newest.setdefault((str(task.subject), figure_of(task) or for_chapter(task)), task)
    return "failed" if any(t.status == "failed" for t in newest.values()) else "idle"


def progress_of(
    chapters: Sequence[Chapter],
    sections: Mapping[UUID, Sequence[Section]],
    tasks: Sequence[DutyTask],
    waiting: int,
    sources: int,
) -> Progress:
    """``tasks`` come newest first and may include other books of the space, which are left out.
    ``waiting``: diagrams of this book the owner has not looked at yet."""
    chapter = {str(c.id): c for c in chapters}
    section = {str(s.id): (c, s) for c in chapters for s in sections.get(c.id, ())}

    def about(task: DutyTask) -> tuple[Chapter | None, Section | None]:
        draft = (task.output or {}).get("draft_id") if task.duty == WRITE else None
        place = anew(task) if task.duty == VISUAL else None
        found = section.get(str(task.subject.get("section_id") or draft or place))
        return found or (chapter.get(str(for_chapter(task))), None)

    mine = [(t, *about(t)) for t in tasks]
    mine = [row for row in mine if row[1] is not None or row[0].duty == PLAN]
    of: dict[str, list[DutyTask]] = {}
    for task, _, _ in mine:
        of.setdefault(task.duty, []).append(task)

    def words(task: DutyTask, on: Chapter | None, at: Section | None) -> str:
        if on is None:
            return ""
        part = task.input.get("section")
        if at is not None:
            return f"第 {on.idx + 1} 章第 {at.idx + 1} 节「{at.title}」"
        if task.duty == WRITE and isinstance(part, dict):
            return f"第 {on.idx + 1} 章「{on.title}」第 {part['number']}/{part['of']} 节"
        return f"第 {on.idx + 1} 章「{on.title}」"

    def step(role: str, duty: str, done: int, total: int, *, asks: bool = False) -> Step:
        rows = [row for row in mine if row[0].duty == duty]
        state = _state(of.get(duty, []), done, total)
        if asks and state not in OPEN:
            state = "approve"
        active = [row for row in rows if row[0].status == "running"]
        starts = [t.changed_at for t, _, _ in active if t.changed_at is not None]
        return Step(
            role,
            state,
            done,
            total,
            tuple(filter(None, (words(*row) for row in active))),
            min(starts, default=None),
        )

    def finished(duty: str) -> set[str]:
        done = [t for t in of.get(duty, []) if t.status == "done"]
        return {str(t.subject.get("section_id") or for_chapter(t)) for t in done}

    checked = {
        key
        for key, t in checks_of(of.get(CHECK, []) + of.get(WRITE, [])).items()
        if t.status == "done"
    }
    final = {str(c.id) for c in chapters if c.status == "final"}
    drawn = {figure_of(t) or for_chapter(t) for t in of.get(VISUAL, []) if t.status == "done"}
    places = {
        str(c.id): [key for s in sections.get(c.id, ()) for key in figures_of(s)] or [str(c.id)]
        for c in chapters
    }
    over = {key for key, (c, _) in section.items() if c.status == "final"}
    planning = [c for c in chapters if c.status == "outline"]
    total = sum(planned(c, sections.get(c.id, ())) for c in chapters)
    steps = (
        Step("collect", "done", sources, sources)
        if sources
        else step("collect", PLAN, 0, 1 if chapters else 0),
        step(
            "outline",
            OUTLINE,
            len(chapters) - len(planning),
            len(chapters),
            asks=any(parts_of(c) for c in planning),
        ),
        step("write", WRITE, len(section), total),
        step(
            "visual",
            VISUAL,
            sum(key in drawn or c in final for c, keys in places.items() for key in keys),
            sum(map(len, places.values())),
            asks=waiting > 0,
        ),
        step("voice", VOICE, len(finished(VOICE) & section.keys()), 0),
        step("check", CHECK, len((checked & section.keys()) | over), total),
        step(
            "questions",
            QUESTIONS,
            len((finished(QUESTIONS) & chapter.keys()) | final),
            len(chapters),
        ),
    )
    # Writing is most of the work, so it is most of the bar.
    weights = {"outline": 10, "write": 55, "visual": 10, "check": 20, "questions": 5}
    percent = sum(weights.get(s.role, 0) * min(1.0, s.done / s.total) for s in steps if s.total)
    # Only whole work is 100 percent.
    whole = all(s.done >= s.total for s in steps if s.role in weights)
    return Progress(
        100 if whole and chapters else min(99, int(percent)),
        any(t.status in OPEN for t, _, _ in mine),
        steps,
        tuple(
            Entry(t, _told(t, s) if t.status == "done" else words(t, c, s), c, s)
            for t, c, s in mine
        ),
    )
