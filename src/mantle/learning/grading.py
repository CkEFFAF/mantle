"""Question checks and grading (m31 §4.12.1, m31a §7; L-11). Pure functions, server-side only.

``part`` is the share answered correctly (0–1); the score subtracts 15 % per hint used. Short
answers are graded by keyword rules here (each point's rubric words); the result says so.
"""

import json
import re
from dataclasses import dataclass
from typing import Any, TypeGuard

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.substrate.learning_protocol import InvalidLearning

TYPES = (
    "hot",
    "blank",
    "order",
    "match",
    "grid",
    "tf",
    "single",
    "multi",
    "crash",
    "short",
    "case",
)
INTERACTIVE = frozenset({"hot", "order", "match", "grid", "crash"})
HINT_COST = 0.15


@dataclass(frozen=True, slots=True)
class Grade:
    part: float
    feedback: str
    points: list[JsonObject] | None = None


def _list(value: Any, name: str, low: int, high: int) -> list[Any]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise InvalidLearning(name)
    return value


def _bounded(value: JsonValue, name: str) -> None:
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        raise InvalidLearning(name) from None
    if len(raw) > 16384 or b"\\u0000" in raw:
        raise InvalidLearning(name)


def _label(value: Any) -> bool:
    return type(value) in (str, int, float)


def _index(value: Any, length: int) -> bool:
    return type(value) is int and 0 <= value < length


def _indices(value: Any, length: int) -> TypeGuard[list[int]]:
    return (
        isinstance(value, list)
        and 0 < len(value) <= length
        and all(_index(i, length) for i in value)
        and len(set(value)) == len(value)
    )


def _response(kind: str, body: Any, value: Any) -> None:
    """Reject malformed responses before they can consume a try or enter JSONB."""
    _bounded(value, "response")
    if not isinstance(value, dict):
        raise InvalidLearning("response")
    ok = False
    if kind == "single":
        ok = _index(value.get("index"), len(body["options"]))
    elif kind == "multi":
        ok = _indices(value.get("indices"), len(body["options"]))
    elif kind == "hot":
        ids = value.get("ids")
        ok = (
            isinstance(ids, list)
            and 0 < len(ids) <= len(body["selectable"])
            and all(_label(i) and i in body["selectable"] for i in ids)
            and len(set(ids)) == len(ids)
        )
    elif kind == "blank":
        values = value.get("values")
        ok = isinstance(values, list) and 1 <= len(values) <= 8 and all(_label(v) for v in values)
    elif kind == "order":
        order = value.get("order")
        ok = _indices(order, len(body["items"])) and len(order) == len(body["items"])
    elif kind == "match":
        pairs = value.get("pairs")
        ok = (
            isinstance(pairs, dict)
            and set(pairs) == {str(i) for i in range(len(body["left"]))}
            and all(_index(i, len(body["right"])) for i in pairs.values())
        )
    elif kind == "grid":
        cells = value.get("cells")
        ok = isinstance(cells, dict) and all(
            _index(cells.get(f"{i}:{j}"), len(col[1]))
            for i in range(len(body["rows"]))
            for j, col in enumerate(body["cols"])
        )
    elif kind == "tf":
        ok = isinstance(value.get("value"), bool) and (
            value.get("reason") is None or _index(value["reason"], len(body.get("reasons", [])))
        )
    elif kind == "crash":
        ok = _index(value.get("gap"), len(body["steps"]) + 1)
    elif kind == "short":
        text = value.get("text")
        ok = isinstance(text, str) and bool(text.strip()) and len(text) <= 4000
    elif kind == "case":
        ok = _index(value.get("sub_idx"), len(body["subs"]))
    if not ok:
        raise InvalidLearning("response")


def check_question(kind: str, payload: JsonObject, solution: JsonValue) -> None:
    """Shape checks for a question before it is stored (m31a §7)."""
    body: Any = payload
    answer: Any = solution
    if kind not in TYPES:
        raise InvalidLearning("type")
    _bounded(payload, "body")
    _bounded(solution, "answer")
    for key in ("options", "items", "left", "right", "rows", "steps", "selectable", "reasons"):
        if key in payload:
            labels = _list(body[key], key, 0, 30)
            if any(not _label(label) for label in labels):
                raise InvalidLearning(key)
    q = body.get("q")
    if not isinstance(q, str) or not q.strip() or len(q) > 400:
        raise InvalidLearning("q")
    if kind in ("single", "multi"):
        options = _list(body.get("options"), "options", 2, 8)
        indices = (
            [answer.get("index")]
            if kind == "single" and isinstance(answer, dict)
            else (answer.get("indices") if isinstance(answer, dict) else None)
        )
        if not _indices(indices, len(options)):
            raise InvalidLearning("answer")
    elif kind == "hot":
        selectable = _list(body.get("selectable"), "selectable", 2, 30)
        ids = answer.get("ids") if isinstance(answer, dict) else None
        if (
            len(set(selectable)) != len(selectable)
            or not isinstance(ids, list)
            or not ids
            or any(not _label(i) or i not in selectable for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise InvalidLearning("answer")
    elif kind == "blank":
        text = body.get("text")
        blanks = _list(answer, "answer", 1, 8)
        if not isinstance(text, str) or set(re.findall(r"\{\{(\d+)\}\}", text)) != {
            str(i) for i in range(len(blanks))
        }:
            raise InvalidLearning("text")
        for blank in blanks:
            if not isinstance(blank, dict):
                raise InvalidLearning("answer")
            if "num" in blank:
                if (
                    type(blank["num"]) not in (int, float)
                    or type(blank.get("tol", 0)) not in (int, float)
                    or blank.get("tol", 0) < 0
                ):
                    raise InvalidLearning("answer")
            elif not all(
                isinstance(x, str) and x.strip()
                for x in _list(blank.get("accept"), "answer", 1, 30)
            ):
                raise InvalidLearning("answer")
    elif kind == "order":
        items = _list(body.get("items"), "items", 2, 8)
        order = answer.get("order") if isinstance(answer, dict) else None
        if not _indices(order, len(items)) or len(order) != len(items):
            raise InvalidLearning("answer")
    elif kind == "match":
        left, right = _list(body.get("left"), "left", 2, 8), _list(body.get("right"), "right", 2, 8)
        pairs = answer.get("pairs") if isinstance(answer, dict) else None
        if (
            not isinstance(pairs, dict)
            or set(pairs) != {str(i) for i in range(len(left))}
            or any(not _index(v, len(right)) for v in pairs.values())
        ):
            raise InvalidLearning("answer")
    elif kind == "grid":
        rows, cols = _list(body.get("rows"), "rows", 1, 8), _list(body.get("cols"), "cols", 1, 5)
        for col in cols:
            _list(col, "cols", 2, 2)
            if not _label(col[0]) or not all(_label(x) for x in _list(col[1], "cols", 1, 30)):
                raise InvalidLearning("cols")
        cells = answer.get("cells") if isinstance(answer, dict) else None
        if (
            not isinstance(cells, list)
            or len(cells) != len(rows)
            or any(not isinstance(r, list) or len(r) != len(cols) for r in cells)
            or any(not _index(v, len(cols[j][1])) for r in cells for j, v in enumerate(r))
        ):
            raise InvalidLearning("answer")
    elif kind == "tf":
        if (
            not isinstance(body.get("statement"), str)
            or not isinstance(answer, dict)
            or not isinstance(answer.get("value"), bool)
            or (
                answer.get("reason") is not None
                and not _index(answer["reason"], len(body.get("reasons", [])))
            )
        ):
            raise InvalidLearning("answer")
    elif kind == "crash":
        steps = _list(body.get("steps"), "steps", 2, 10)
        gap = answer.get("gap") if isinstance(answer, dict) else None
        if not _index(gap, len(steps) + 1):
            raise InvalidLearning("answer")
        if "outcomes" in body and not all(
            isinstance(v, str)
            for v in _list(body["outcomes"], "outcomes", len(steps) + 1, len(steps) + 1)
        ):
            raise InvalidLearning("outcomes")
    elif kind == "short":
        for point in _list(body.get("points"), "points", 1, 6):
            if (
                not isinstance(point, dict)
                or not isinstance(point.get("label"), str)
                or not isinstance(point.get("rubric"), list)
                or not point["rubric"]
                or any(not isinstance(word, str) or not word.strip() for word in point["rubric"])
            ):
                raise InvalidLearning("points")
    else:  # case
        if not isinstance(body.get("scenario"), str):
            raise InvalidLearning("scenario")
        subs = _list(body.get("subs"), "subs", 2, 4)
        answers = _list(answer, "answer", len(subs), len(subs))
        for sub, sub_answer in zip(subs, answers, strict=True):
            if not isinstance(sub, dict) or sub.get("type") in ("case", None):
                raise InvalidLearning("subs")
            if not all(
                isinstance(h, str) and h.strip() and len(h) <= 200
                for h in _list(sub.get("hints", []), "hints", 0, 3)
            ):
                raise InvalidLearning("hints")
            if not isinstance(sub.get("explain", ""), str) or len(sub.get("explain", "")) > 800:
                raise InvalidLearning("explain")
            check_question(str(sub["type"]), sub, sub_answer)


def _set_part(chosen: list[Any], right: list[Any]) -> tuple[float, str]:
    good = len(set(chosen) & set(right))
    bad = len(set(chosen) - set(right))
    part = max(0.0, (good - bad) / len(right))
    missed = len(set(right) - set(chosen))
    return part, f"选对 {good} 个" + (f"，选错 {bad} 个" if bad else "") + (
        f"，漏了 {missed} 个" if missed else ""
    )


def grade(kind: str, payload: JsonObject, solution: JsonValue, response: JsonValue) -> Grade:
    _response(kind, payload, response)
    body: Any = payload
    r: Any = response if isinstance(response, dict) else {}
    a: Any = solution
    if kind == "single":
        ok = r.get("index") == a.get("index")
        return Grade(1.0 if ok else 0.0, "对了" if ok else "选错了")
    if kind == "multi":
        part, text = _set_part(list(r.get("indices") or []), list(a["indices"]))
        return Grade(part, text)
    if kind == "hot":
        part, text = _set_part(list(r.get("ids") or []), list(a["ids"]))
        return Grade(part, text)
    if kind == "blank":
        values = list(r.get("values") or [])
        right = 0
        wrong: list[int] = []
        for i, blank in enumerate(a):
            got = values[i] if i < len(values) else None
            if "num" in blank:
                try:
                    ok = (
                        abs(float(str(got)) - float(blank["num"]))
                        <= abs(float(blank["num"])) * float(blank.get("tol", 0.0)) + 1e-9
                    )
                except (TypeError, ValueError, OverflowError):
                    ok = False
            else:
                ok = isinstance(got, str) and got.strip().casefold() in {
                    str(x).casefold() for x in blank["accept"]
                }
            right += ok
            if not ok:
                wrong.append(i + 1)
        return Grade(
            right / len(a), "全对" if not wrong else "第 " + "、".join(map(str, wrong)) + " 空不对"
        )
    if kind == "order":
        given = list(r.get("order") or [])
        right_order = list(a["order"])
        if given == right_order:
            return Grade(1.0, "顺序全对")
        hits = sum(1 for x, y in zip(given, right_order, strict=False) if x == y)
        return Grade(round(hits / len(right_order) * 0.6, 4), f"{hits} 个位置对")
    if kind == "match":
        pairs = {str(k): v for k, v in (r.get("pairs") or {}).items()}
        hits = sum(1 for k, v in a["pairs"].items() if pairs.get(str(k)) == v)
        return Grade(hits / len(a["pairs"]), f"配对对了 {hits} 组，共 {len(a['pairs'])} 组")
    if kind == "grid":
        cells = r.get("cells") or {}
        total = sum(len(row) for row in a["cells"])
        hits = sum(
            1
            for i, row in enumerate(a["cells"])
            for j, v in enumerate(row)
            if cells.get(f"{i}:{j}") == v
        )
        return Grade(hits / total, f"对了 {hits} 格，共 {total} 格")
    if kind == "tf":
        if r.get("value") != a["value"]:
            return Grade(0.0, "判断不对")
        if (
            a["value"] is False
            and a.get("reason") is not None
            and r.get("reason") != a.get("reason")
        ):
            return Grade(0.5, "判断对了，理由不对")
        return Grade(1.0, "判断对了")
    if kind == "crash":
        ok = r.get("gap") == a["gap"]
        return Grade(1.0 if ok else 0.0, "位置对了" if ok else "不是这里")
    if kind == "short":
        text = str(r.get("text", "")).casefold()
        points: list[JsonObject] = []
        for point in body["points"]:
            words = [str(w) for w in point.get("rubric", [])]
            found = next((w for w in words if w.casefold() in text), None)
            points.append({"label": point["label"], "hit": found is not None, "quote": found})
        hits = sum(1 for p in points if p["hit"])
        return Grade(
            hits / len(points),
            f"命中 {hits} / {len(points)} 个要点（关键词辅助，请自己核对）",
            points,
        )
    # case: the response names one sub-question; the session averages subs.
    sub_idx = r.get("sub_idx")
    subs = body["subs"]
    if not isinstance(sub_idx, int) or not 0 <= sub_idx < len(subs):
        raise InvalidLearning("sub_idx")
    sub = subs[sub_idx]
    return grade(str(sub["type"]), sub, a[sub_idx], r.get("response"))


def score(part: float, hints_used: int, *, gave_up: bool = False) -> float:
    return 0.0 if gave_up else round(max(0.0, part - HINT_COST * hints_used), 4)
