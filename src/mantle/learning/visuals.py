"""Visuals and blackboard lessons (m31 §4.8, m31a §3–4; L-07, L-08).

The illustrator bot sends a component spec with its explanation; it is checked here (component
and SVG element whitelists, legend variables only, no references out, six-part explanation with
one step per spec step) and stored as a candidate until the user approves it.
"""

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    LearningStore,
)
from mantle.substrate.learning_visuals_protocol import Lesson, Visual, VisualKind, VisualStore
from mantle.substrate.protocol import UnitOfWork

from .visual_checker import Issue, check_frames

COMPONENTS = frozenset(
    {
        "svg",
        "image",
        "bitmap",
        "pictogram",
        "tokens",
        "vector",
        "matrix",
        "heatmap",
        "pagetree",
        "chain",
        "lanes",
        "numberline",
        "bars",
        "plot",
        "flowbox",
        "box",
        "arrow",
        "label",
    }
)
LEGEND = frozenset({"q", "k", "v", "o", "hi", "x", "mut", "fg", "surface", "line", "teal", "note"})
PRIMITIVES = frozenset({"t", "l", "a", "b", "g", "f", "r", "k"})
_FORBIDDEN = re.compile(
    r"(https?:|javascript:|data:|<\s*script|foreignObject|\bhref\b|\bon[a-z]+\s*=)", re.IGNORECASE
)
_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


HINTS = {
    "svg": "手画 svg 只能用形状、文字、渐变和 animate 类标签；引用只能指向图里自己的 id；不能有 style 里的网址、脚本、外部链接",
    "spec": "文字里不能有网址、脚本或事件属性，字段值要是普通数据",
    "components": "1–20 个组件，type 和颜色名要用说明里列出的，label 和 box 的 size 是数字",
    "image": "图片只能写 prompt，不能写 src",
    "steps": "1–12 步，每步都有 say，不超过 200 字",
    "legend": "spec.legend 可以不写；写就只列颜色名。图例的说明写在 explanation.legend",
    "explanation.steps": "数量与 spec.steps 相同",
    "explanation.myths": "至少 2 条",
    "explanation.quiz": "写成 {q, a}",
    "node_ids": "至少一个，只能用 nodes 里的 id",
    "output": "字段不全或类型不对：space_id、key（小写字母、数字、-）、title、kind、spec、explanation、node_ids",
}
"""What to do about a refused draft, by the place it names."""


def _no_escape(value: Any) -> None:
    if _FORBIDDEN.search(str(value)):
        raise InvalidLearning("spec")


_SVG_TAGS = frozenset(
    "svg g path circle ellipse line rect polygon polyline text tspan title desc defs "
    "marker pattern clipPath mask use linearGradient radialGradient stop animate "
    "animateTransform animateMotion mpath".split()
)
_SVG_NAMESPACES = ("{http://www.w3.org/2000/svg}", "{http://www.w3.org/1999/xlink}")
_CODE = frozenset(
    {"__proto__", "constructor", "prototype", "module", "module_blob_id", "html", "script", "code"}
)
_FRAGMENT = re.compile(r"#[A-Za-z][\w-]{0,40}")


def _svg(markup: object) -> None:
    # sanitizeSvg in the shared renderer runs too. Parse the original attributes here
    # to catch encoded URLs, malformed markup and animated changes to active attributes.
    if not isinstance(markup, str) or "<!" in markup or "<?" in markup:
        raise InvalidLearning("svg")
    try:
        root = ET.fromstring(markup)
    except ET.ParseError:
        raise InvalidLearning("svg") from None
    if root.tag.removeprefix(_SVG_NAMESPACES[0]) != "svg":
        raise InvalidLearning("svg")
    ids = {node.get("id") for node in root.iter()}
    for element in root.iter():
        if element.tag.removeprefix(_SVG_NAMESPACES[0]) not in _SVG_TAGS:
            raise InvalidLearning("svg")
        for attr, value in element.items():
            name = attr.removeprefix(_SVG_NAMESPACES[1]).lower()
            if name.startswith(("on", "{")) or any(c in value for c in ("\\", "/*", "@")):
                raise InvalidLearning("svg")
            if name == "attributename" and (
                not re.fullmatch("[a-zA-Z][a-zA-Z0-9-]*", value)
                or value.lower().startswith("on")
                or value.lower() in ("href", "style", "src", "id")
            ):
                raise InvalidLearning("svg")
            if name == "href" and (not _FRAGMENT.fullmatch(value) or value[1:] not in ids):
                raise InvalidLearning("svg")
            if re.search(r"(?:url\s*\(|javascript:|data:|https?:|asset:)", value, re.I):
                match = re.fullmatch(r"url\((#[A-Za-z][\w-]{0,40})\)", value)
                if not match or match[1][1:] not in ids:
                    raise InvalidLearning("svg")


def _plain(value: object, depth: int = 0) -> None:
    if depth > 32:
        raise InvalidLearning("spec")
    if isinstance(value, dict):
        for name, child in value.items():
            if name.lower() in _CODE or "\0" in name:
                raise InvalidLearning("spec")
            _no_escape(name)
            _plain(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _plain(child, depth + 1)
    elif isinstance(value, str):
        if "\0" in value or "asset:" in value.lower():
            raise InvalidLearning("spec")
        _no_escape(value)


def _snapshot(value: JsonObject, limit: int) -> JsonObject:
    """Detach what will be stored from mutable caller data before awaiting the worker."""
    try:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        if len(data) <= limit:
            result = json.loads(data)
            if isinstance(result, dict):
                return result
    except (TypeError, ValueError, RecursionError):
        pass
    raise InvalidLearning("spec")


def check_visual(spec: JsonObject, about: JsonObject) -> tuple[JsonObject, JsonObject]:
    """Cheap data preflight for staged tool drafts. Every save also renders in a worker."""
    spec = _snapshot(spec, 65536)
    explanation = _snapshot(about, 16384)
    components = spec.get("components")
    steps = spec.get("steps")
    if not isinstance(components, list) or not 1 <= len(components) <= 20:
        raise InvalidLearning("components")
    free = True
    legacy = "renderer" not in spec and all(
        isinstance(c, dict) and "id" not in c and c.get("type") not in ("svg", "image")
        for c in components
    )
    for i, component in enumerate(components):
        if not isinstance(component, dict):
            raise InvalidLearning("components")
        kind = component.get("type")
        if not isinstance(kind, str) or kind not in COMPONENTS:
            raise InvalidLearning("components")
        free &= kind in ("svg", "image")
        # Pre-0012 drafts used anonymous components and caption instead of say.
        if legacy:
            component["id"] = f"part{i}"
        # These fields are used directly in paint and font-size attributes.
        if (
            kind in ("label", "box")
            and "size" in component
            and type(component["size"]) not in (int, float)
        ):
            raise InvalidLearning("components")
        if kind == "box" and "fill" in component and str(component["fill"]) not in LEGEND:
            raise InvalidLearning("components")
        for part in (
            ("items",) if kind == "bars" else ("curves", "points") if kind == "plot" else ()
        ):
            if isinstance(items := component.get(part), list) and any(
                isinstance(it, dict) and "role" in it and str(it["role"]) not in LEGEND
                for it in items
            ):
                raise InvalidLearning("components")
        if kind == "svg":
            _svg(component.get("markup"))
            _plain({k: v for k, v in component.items() if k != "markup"})
        else:
            if kind == "image" and "src" in component:
                # V-09 must first provide a tenant-scoped learning asset lookup. A library
                # blob hash or a caller-provided identifier alone is not proof of ownership.
                if str(component["src"]).startswith("asset:"):
                    raise LearningNotFound
                raise InvalidLearning("image")
            _plain(component)
    if legacy:
        spec = _snapshot(spec, 65536)
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise InvalidLearning("steps")
    for step in steps:
        if not isinstance(step, dict):
            raise InvalidLearning("steps")
        caption = step.get("say", step.get("caption"))
        if not free and (not isinstance(caption, str) or len(caption) > 200):
            raise InvalidLearning("steps")
    legend = spec.get("legend", [])
    if not isinstance(legend, list) or any(
        not isinstance(item, str) or item not in LEGEND for item in legend
    ):
        raise InvalidLearning("legend")
    _plain({k: v for k, v in spec.items() if k != "components"})
    for part in ("what", "legend", "steps", "myths", "remember", "quiz"):
        if not explanation.get(part):
            raise InvalidLearning(f"explanation.{part}")
    told = explanation.get("steps")
    if not isinstance(told, list) or len(told) != len(steps):
        raise InvalidLearning("explanation.steps")
    myths = explanation.get("myths")
    if not isinstance(myths, list) or (not free and len(myths) < 2):
        raise InvalidLearning("explanation.myths")
    quiz = explanation.get("quiz")
    if not isinstance(quiz, dict) or not quiz.get("q") or not quiz.get("a"):
        raise InvalidLearning("explanation.quiz")
    texts = [explanation["what"], explanation["remember"], quiz["q"], quiz["a"], *told, *myths]
    if any(not isinstance(text, str) or not text.strip() for text in texts):
        raise InvalidLearning("explanation")
    _plain(explanation)
    return spec, explanation


def _primitive(item: Any, grids: list[tuple[int, int]]) -> bool:
    """One board mark in the 640 × 360 frame (m31a §4). ``grids`` collects the matrices so far."""
    if (
        not isinstance(item, list)
        or not item
        or not isinstance(item[0], str)
        or item[0] not in PRIMITIVES
    ):
        return False
    kind, args = item[0], item[1:]

    def spots(values: list[Any]) -> bool:
        return all(type(v) in (int, float) and -40 <= v <= 680 for v in values)

    def words(value: Any) -> bool:
        return isinstance(value, str) and len(value) <= 80

    if kind == "t":
        return len(args) in (3, 4) and spots(args[:2]) and words(args[2]) and bool(args[2].strip())
    if kind in ("l", "a"):
        return len(args) == 4 and spots(args)
    if kind == "b":
        return len(args) in (4, 5) and spots(args[:4]) and (len(args) == 4 or words(args[4]))
    if kind == "r":
        return len(args) == 3 and spots(args) and args[2] > 0
    if kind == "k":
        return (
            len(args) == 3
            and spots(args[:2])
            and isinstance(args[2], list)
            and 1 <= len(args[2]) <= 16
            and all(words(str(k)) and isinstance(k, (str, int, float)) for k in args[2])
        )
    if kind == "g":
        ok = len(args) == 5 and spots(args) and all(type(n) is int for n in args[2:4])
        if ok and 1 <= args[2] <= 12 and 1 <= args[3] <= 16 and args[4] > 0:
            grids.append((args[2], args[3]))
            return True
        return False
    if len(args) != 4 or any(type(n) is not int for n in args[:3]) or args[3] not in tuple(LEGEND):
        return False
    grid, row, column = args[:3]
    if not 0 <= grid < len(grids):
        return False
    rows, columns = grids[grid]
    return bool(0 <= row < rows and 0 <= column < columns)


def check_beats(beats: Any) -> tuple[JsonObject, ...]:
    if not isinstance(beats, list) or not 1 <= len(beats) <= 40:
        raise InvalidLearning("beats")
    out = []
    grids: list[tuple[int, int]] = []
    for beat in beats:
        if (
            not isinstance(beat, list)
            or len(beat) != 4
            or not isinstance(beat[2], str)
            or not isinstance(beat[3], list)
        ):
            raise InvalidLearning("beats")
        start, length = beat[0], beat[1]
        if (
            not isinstance(start, (int, float))
            or not isinstance(length, (int, float))
            or length <= 0
            or len(beat[2]) > 120
        ):
            raise InvalidLearning("beats")
        if len(beat[3]) > 40 or not all(_primitive(item, grids) for item in beat[3]):
            raise InvalidLearning("beats")
        _no_escape(beat)
        out.append(beat)
    return tuple(out)  # type: ignore[arg-type]


class Visuals:
    def __init__(
        self,
        store: VisualStore,
        web: LearningStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.web, self._ids, self._now = store, web, ids, now

    def now(self) -> datetime:
        return self._now()

    async def _inspect(
        self,
        ctx: TenantContext,
        space_id: UUID,
        node_ids: tuple[UUID, ...],
        spec: JsonObject,
        explanation: JsonObject,
    ) -> tuple[JsonObject, JsonObject, tuple[Issue, ...]]:
        if not any(space.id == space_id for space in await self.web.spaces(ctx)):
            raise LearningNotFound
        if len(node_ids) > 12:
            raise InvalidLearning("node_ids")
        if node_ids and not set(node_ids) <= {
            row.node_id for row in await self.web.memberships(ctx, space_id)
        }:
            raise LearningNotFound
        spec, explanation = check_visual(spec, explanation)
        issues = await check_frames(spec, explanation)
        return spec, explanation, issues

    async def propose(
        self,
        ctx: TenantContext,
        space_id: UUID,
        key: str,
        title: str,
        kind: VisualKind,
        spec: JsonObject,
        explanation: JsonObject,
        *,
        node_ids: tuple[UUID, ...] = (),
        executor: str = "",
        origin: str = "agent",
        warnings: list[Issue] | None = None,
        previous: Visual | None = None,
    ) -> Visual:
        """A new candidate, or with ``previous`` its next version after the owner sent it back.

        One that was never approved is redone in place. An approved one stays in use and the new
        version waits beside it as a candidate that replaces it.
        """
        if (
            _KEY.fullmatch(key) is None
            or not title.strip()
            or len(title) > 80
            or kind not in ("flow", "lab", "structure", "sequence")
        ):
            raise InvalidLearning("visual")
        spec, explanation, issues = await self._inspect(ctx, space_id, node_ids, spec, explanation)
        if warnings is not None:
            warnings.extend(issues)
        if previous is not None and previous.status == "rejected":
            return await self.store.save_visual(
                ctx,
                replace(
                    previous,
                    title=title.strip(),
                    kind=kind,
                    spec=spec,
                    explanation=explanation,
                    node_ids=node_ids,
                    status="candidate",
                ),
                self._now(),
                expected=previous.version,
            )
        new = self._ids()
        if previous is not None:
            if previous.status != "approved":
                raise LearningConflict(previous.version)
            key = f"{previous.key[:27]}-{new.hex[-12:]}"
        return await self.store.save_visual(
            ctx,
            Visual(
                new,
                space_id,
                key,
                title.strip(),
                kind,
                spec,
                explanation,
                node_ids,
                origin,
                executor[:80],
                "approved" if origin == "user" else "candidate",
                replaces=None if previous is None else previous.id,
            ),
            self._now(),
        )

    async def decide(
        self,
        ctx: TenantContext,
        visual_id: UUID,
        action: Literal["approve", "reject"],
        reason: str,
        expected: int,
        *,
        work: UnitOfWork | None = None,
    ) -> Visual:
        visual = await self.store.get_visual(ctx, visual_id)
        if visual.status != "candidate" or expected != visual.version:
            raise LearningConflict(visual.version)
        if action == "approve":
            # Old, still-pending records may only have passed the legacy shape checks.
            spec, explanation, _ = await self._inspect(
                ctx, visual.space_id, visual.node_ids, visual.spec, visual.explanation
            )
            visual = replace(visual, spec=spec, explanation=explanation)
            if visual.replaces is not None:
                return await self.store.replace_visual(ctx, visual, self._now(), expected=expected)
        return await self.store.save_visual(
            ctx,
            replace(
                visual,
                status="approved" if action == "approve" else "rejected",
                reject_reason=reason[:300] if action == "reject" else "",
            ),
            self._now(),
            expected=expected,
            work=work,
        )

    async def save_lesson(
        self, ctx: TenantContext, section_id: UUID, title: str, beats: Any
    ) -> Lesson:
        if not title.strip() or len(title) > 80:
            raise InvalidLearning("title")
        return await self.store.save_lesson(
            ctx, Lesson(self._ids(), section_id, title.strip(), check_beats(beats)), self._now()
        )
