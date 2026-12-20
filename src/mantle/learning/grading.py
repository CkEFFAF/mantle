"""Question checks and grading (m31 §4.12.1, m31a §7; L-11). Pure functions, server-side only.

``part`` is the share answered correctly (0–1); the score subtracts 15 % per hint used. Short
answers are graded by keyword rules here (each point's rubric words); the result says so.
"""

from dataclasses import dataclass
from typing import Any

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


def check_question(kind: str, payload: JsonObject, solution: JsonValue) -> None:
    """Shape checks for a question before it is stored (m31a §7)."""
    body: Any = payload
    answer: Any = solution
    if kind not in TYPES:
        raise InvalidLearning("type")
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
        if (
            not isinstance(indices, list)
            or not indices
            or any(not isinstance(i, int) or not 0 <= i < len(options) for i in indices)
        ):
            raise InvalidLearning("answer")
    elif kind == "hot":
        selectable = _list(body.get("selectable"), "selectable", 2, 30)
        ids = answer.get("ids") if isinstance(answer, dict) else None
        if not isinstance(ids, list) or not ids or any(i not in selectable for i in ids):
            raise InvalidLearning("answer")
    elif kind == "blank":
        text = body.get("text")
        blanks = _list(answer, "answer", 1, 8)
        if not isinstance(text, str) or any(f"{{{{{i}}}}}" not in text for i in range(len(blanks))):
            raise InvalidLearning("text")
        for blank in blanks:
            if not isinstance(blank, dict) or not (
                "num" in blank or isinstance(blank.get("accept"), list)
            ):
                raise InvalidLearning("answer")
    elif kind == "order":
        items = _list(body.get("items"), "items", 2, 8)
        order = answer.get("order") if isinstance(answer, dict) else None
        if not isinstance(order, list) or sorted(order) != list(range(len(items))):
            raise InvalidLearning("answer")
    elif kind == "match":
        left, right = _list(body.get("left"), "left", 2, 8), _list(body.get("right"), "right", 2, 8)
        pairs = answer.get("pairs") if isinstance(answer, dict) else None
        if (
            not isinstance(pairs, dict)
            or len(pairs) != len(left)
            or any(
                not str(k).isdigit()
                or int(k) >= len(left)
                or not isinstance(v, int)
                or not 0 <= v < len(right)
                for k, v in pairs.items()
            )
        ):
            raise InvalidLearning("answer")
    elif kind == "grid":
        rows, cols = _list(body.get("rows"), "rows", 1, 8), _list(body.get("cols"), "cols", 1, 5)
        cells = answer.get("cells") if isinstance(answer, dict) else None
        if (
            not isinstance(cells, list)
            or len(cells) != len(rows)
            or any(not isinstance(r, list) or len(r) != len(cols) for r in cells)
        ):
            raise InvalidLearning("answer")
    elif kind == "tf":
        if (
            not isinstance(body.get("statement"), str)
            or not isinstance(answer, dict)
            or not isinstance(answer.get("value"), bool)
        ):
            raise InvalidLearning("answer")
    elif kind == "crash":
        steps = _list(body.get("steps"), "steps", 2, 10)
        gap = answer.get("gap") if isinstance(answer, dict) else None
        if not isinstance(gap, int) or not 0 <= gap <= len(steps):
            raise InvalidLearning("answer")
    elif kind == "short":
        for point in _list(body.get("points"), "points", 1, 6):
            if (
                not isinstance(point, dict)
                or not isinstance(point.get("label"), str)
                or not isinstance(point.get("rubric"), list)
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
                except (TypeError, ValueError):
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
