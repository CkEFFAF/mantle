"""Learning content as Markdown, for whoever reviews it (0018 §7).

The bots of a council and the owner read the same words, so a quoted sentence is always found again.
"""

import json
import re
from collections.abc import Mapping
from typing import cast

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.substrate.learning_content_protocol import Section
from mantle.substrate.learning_exam_protocol import Question
from mantle.substrate.learning_visuals_protocol import Visual

_TERM = re.compile(r"\[\[[0-9a-f-]{36}\|([^\]]+)\]\]", re.I)
_TYPES = {
    "hot": "点图",
    "blank": "填空",
    "order": "排序",
    "match": "配对",
    "grid": "分析表",
    "tf": "判断 + 理由",
    "multi": "多选",
    "single": "单选",
    "short": "简答",
    "crash": "时间线",
    "case": "案例",
}
_TITLED = {"sum": "小结", "note": "易错", "ans30": "面试怎么答（30 秒）"}


def _words(value: object) -> str:
    return _TERM.sub(r"\1", str(value or "")).strip()


def _raw(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _rows(value: object) -> list[JsonObject]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _many(value: object) -> list[JsonValue]:
    return value if isinstance(value, list) else []


def _basis(cite: object, sources: Mapping[str, str]) -> str:
    """Where a sentence comes from, in words."""
    if not isinstance(cite, dict) or cite.get("kind") == "unsourced":
        return "没有出处"
    kind = cite.get("kind")
    if kind == "reason":
        return "推理或示例，不是引用"
    if kind == "edited":
        before = cite.get("orig_cite")
        return f"用户改过，原来的出处：{_basis(before, sources)}" if before else "用户改过"
    if kind == "calc":
        return f"计算 {_words(cite.get('expr'))}"
    if kind == "link":
        where = "知识点之间的联系"
    else:
        where = f"《{sources.get(str(cite.get('source_id')), '资料')}》"
    return f"{where}「{_words(cite.get('quote'))}」"


def _block(block: JsonObject, sources: Mapping[str, str]) -> str:
    kind = str(block.get("t"))
    if kind == "p":
        lines = _rows(block.get("s"))
        text = "\n".join(_words(line.get("text")) for line in lines)
        notes = [f"> 第 {n} 句：{_basis(x.get('cite'), sources)}" for n, x in enumerate(lines, 1)]
        return f"{text}\n\n" + "\n".join(notes)
    if kind in _TITLED:
        return f"**{_TITLED[kind]}**\n{_words(block.get('text'))}"
    if kind == "list":
        return _listed(_many(block.get("items")))
    if kind == "flow":
        steps = [
            "：".join(_words(part) for part in step if part)
            for step in _many(block.get("steps"))
            if isinstance(step, list)
        ]
        return f"**流程：{_words(block.get('title'))}**\n\n" + _listed(list[JsonValue](steps))
    if kind == "cmp":
        sides = [cast(JsonObject, block.get(side) or {}) for side in ("a", "b")]
        return "\n".join(
            [
                f"**对比：{_words(block.get('title'))}**",
                f"起点：{_words(block.get('start'))}",
                *(
                    f"{_words(s.get('h'))}："
                    + " → ".join(_words(x) for x in [*_many(s.get("steps")), s.get("end")])
                    for s in sides
                ),
            ]
        )
    if kind == "step":
        return f"### {_words(block.get('text'))}"
    if kind == "table":
        table: list[JsonValue] = [block.get("head"), *_many(block.get("rows"))]
        cells = [[_words(c).replace("|", "\\|") for c in _many(line)] for line in table]
        drawn = ["| " + " | ".join(row) + " |" for row in cells]
        drawn.insert(1, "|" + " --- |" * len(cells[0]))
        title = _words(block.get("title"))
        return (f"**{title}**\n\n" if title else "") + "\n".join(drawn)
    if kind == "code":
        title = _words(block.get("title"))
        return (f"**{title}**\n\n" if title else "") + f"```\n{block.get('text')}\n```"
    if kind == "fig":
        return f"**图解**：{_words(block.get('caption')) or '未命名'}"
    return _raw(block)


def _listed(items: list[JsonValue]) -> str:
    return "\n".join(f"{n}. {_words(item)}" for n, item in enumerate(items, 1))


def section_text(section: Section, sources: Mapping[str, str]) -> str:
    """``sources``: the title of each material by its id."""
    parts = [f"# {_words(section.title)}", *(_block(b, sources) for b in section.blocks)]
    return "\n\n".join(parts)


def _legend(value: object) -> str:
    """A sentence, or pairs of a colour's role and what it stands for."""
    if not isinstance(value, list):
        return _words(value) if isinstance(value, str) else _raw(value)
    pairs = ["：".join(map(_words, row)) if isinstance(row, list) else _words(row) for row in value]
    return "\n".join(f"- {pair}" for pair in pairs)


def visual_text(visual: Visual) -> str:
    """What the learner reads, then what is drawn: one line for each part and each step."""
    spec, about = visual.spec, visual.explanation
    steps, told = _rows(spec.get("steps")), _many(about.get("steps"))
    said = [
        "——".join(
            part
            for part in (
                _words(step.get("say", step.get("caption"))),
                _words(told[n]) if n < len(told) else "",
            )
            if part
        )
        for n, step in enumerate(steps)
    ]
    legend = about.get("legend")
    quiz = about.get("quiz")
    quiz = quiz if isinstance(quiz, dict) else {}
    rest = {k: v for k, v in spec.items() if k not in ("components", "steps")}
    drawn = [_raw(row) for row in (*_rows(spec.get("components")), *steps)]
    parts = [
        f"# {_words(visual.title)}",
        _words(about.get("what")),
        "## 每一步",
        _listed(list[JsonValue](said)),
        "## 图例",
        _legend(legend),
        "## 常见误解",
        _listed(_many(about.get("myths"))),
        "## 要记住的",
        _words(about.get("remember")),
        "## 自测",
        f"问：{_words(quiz.get('q'))}\n答：{_words(quiz.get('a'))}",
        "## 画面数据",
        "```json\n" + "\n".join([*drawn, *([_raw(rest)] if rest else [])]) + "\n```",
    ]
    return "\n\n".join(part for part in parts if part)


def _picked(options: list[JsonValue], index: object) -> str:
    if type(index) is int and 0 <= index < len(options):
        return f"{chr(65 + index)}. {_words(options[index])}"
    return _raw(index)


def _answer(kind: str, body: JsonObject, answer: JsonValue) -> str:
    options = _many(body.get("options"))
    if kind == "single" and isinstance(answer, dict):
        return _picked(options, answer.get("index"))
    if kind == "multi" and isinstance(answer, dict):
        return "\n".join(_picked(options, i) for i in _many(answer.get("indices")))
    if kind == "tf" and isinstance(answer, dict):
        reason = answer.get("reason")
        why = "" if reason is None else "，理由 " + _picked(_many(body.get("reasons")), reason)
        return ("对" if answer.get("value") else "不对") + why
    if kind == "order" and isinstance(answer, dict):
        items = _many(body.get("items"))
        return " → ".join(
            _words(items[i])
            for i in _many(answer.get("order"))
            if type(i) is int and 0 <= i < len(items)
        )
    # The numbers count from 0, as in the data above.
    return "" if answer is None else f"```json\n{_raw(answer)}\n```"


def _asked(
    kind: str, body: JsonObject, answer: JsonValue, explain: str, hints: list[str], level: str
) -> list[str]:
    parts = [f"**{_TYPES.get(kind, kind)}** {_words(body.get('q'))}"]
    for key in ("scenario", "statement", "text"):
        if isinstance(body.get(key), str):
            parts.append(_words(body[key]))
    for key in ("options", "reasons"):
        if options := _many(body.get(key)):
            lines = [f"- {_picked(options, i)}" for i in range(len(options))]
            parts.append("\n".join(lines))
    shown = {"q", "scenario", "statement", "text", "options", "reasons"}
    shown |= {"subs", "type", "explain", "hints"}
    if rest := {k: v for k, v in body.items() if k not in shown}:
        parts.append(f"```json\n{_raw(rest)}\n```")
    if kind != "case":
        parts += [f"{level} 标准答案", _answer(kind, body, answer)]
    if explain.strip():
        parts += [f"{level} 解析", _words(explain)]
    if hints:
        parts += [f"{level} 提示", _listed(list[JsonValue](hints))]
    return [part for part in parts if part]


def question_text(question: Question) -> str:
    """With its answer: whoever reviews a question has to know what it takes for right."""
    body = question.body
    parts = ["# " + _TYPES.get(question.type, question.type) + "题"]
    parts += _asked(
        question.type, body, question.answer, question.explain, list(question.hints), "##"
    )
    if question.type == "case":
        answers = _many(question.answer)
        for n, sub in enumerate(_rows(body.get("subs"))):
            answer = answers[n] if n < len(answers) else None
            hints = [str(hint) for hint in _many(sub.get("hints"))]
            parts.append(f"## 第 {n + 1} 小题")
            parts += _asked(
                str(sub.get("type")), sub, answer, str(sub.get("explain") or ""), hints, "###"
            )
    return "\n\n".join(parts)
