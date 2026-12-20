"""Visuals and blackboard lessons (m31 §4.8, m31a §3–4; L-07, L-08).

The illustrator bot sends a component spec with its explanation; it is checked here (component
and SVG element whitelists, legend variables only, no references out, six-part explanation with
one step per spec step) and stored as a candidate until the user approves it.
"""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningStore
from mantle.substrate.learning_visuals_protocol import Lesson, Visual, VisualKind, VisualStore

COMPONENTS = frozenset(
    {
        "tokens",
        "vector",
        "matrix",
        "heatmap",
        "pagetree",
        "chain",
        "lanes",
        "numberline",
        "bars",
        "flowbox",
        "box",
        "arrow",
        "label",
    }
)
LEGEND = frozenset({"q", "k", "v", "o", "hi", "x", "mut", "fg", "surface", "line", "teal"})
PRIMITIVES = frozenset({"t", "l", "a", "b", "g", "f", "r", "k"})
_FORBIDDEN = re.compile(
    r"(https?:|javascript:|data:|<\s*script|foreignObject|\bhref\b|\bon[a-z]+\s*=)", re.IGNORECASE
)
_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def _no_escape(value: Any) -> None:
    if _FORBIDDEN.search(str(value)):
        raise InvalidLearning("spec")


def check_visual(spec: JsonObject, about: JsonObject) -> None:
    explanation: Any = about
    components = spec.get("components")
    steps = spec.get("steps")
    if not isinstance(components, list) or not 1 <= len(components) <= 20:
        raise InvalidLearning("components")
    for component in components:
        if not isinstance(component, dict) or component.get("type") not in COMPONENTS:
            raise InvalidLearning("components")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise InvalidLearning("steps")
    for step in steps:
        if (
            not isinstance(step, dict)
            or not isinstance(step.get("caption"), str)
            or len(str(step["caption"])) > 200
        ):
            raise InvalidLearning("steps")
    legend = spec.get("legend", [])
    if not isinstance(legend, list) or any(item not in LEGEND for item in legend):
        raise InvalidLearning("legend")
    _no_escape(spec)
    for part in ("what", "legend", "steps", "myths", "remember", "quiz"):
        if not explanation.get(part):
            raise InvalidLearning(f"explanation.{part}")
    told = explanation.get("steps")
    if not isinstance(told, list) or len(told) != len(steps):
        raise InvalidLearning("explanation.steps")
    myths = explanation.get("myths")
    if not isinstance(myths, list) or len(myths) < 2:
        raise InvalidLearning("explanation.myths")
    quiz = explanation.get("quiz")
    if not isinstance(quiz, dict) or not quiz.get("q") or not quiz.get("a"):
        raise InvalidLearning("explanation.quiz")
    _no_escape(explanation)


def check_beats(beats: Any) -> tuple[JsonObject, ...]:
    if not isinstance(beats, list) or not 1 <= len(beats) <= 40:
        raise InvalidLearning("beats")
    out = []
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
        for primitive in beat[3]:
            if not isinstance(primitive, list) or not primitive or primitive[0] not in PRIMITIVES:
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
    ) -> Visual:
        if (
            _KEY.fullmatch(key) is None
            or not title.strip()
            or len(title) > 80
            or kind not in ("flow", "lab", "structure", "sequence")
        ):
            raise InvalidLearning("visual")
        check_visual(spec, explanation)
        if node_ids and len(await self.web.nodes(ctx, ids=node_ids)) != len(set(node_ids)):
            raise InvalidLearning("node_ids")
        return await self.store.save_visual(
            ctx,
            Visual(
                self._ids(),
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
    ) -> Visual:
        visual = await self.store.get_visual(ctx, visual_id)
        if visual.status != "candidate":
            raise LearningConflict(visual.version)
        return await self.store.save_visual(
            ctx,
            replace(
                visual,
                status="approved" if action == "approve" else "rejected",
                reject_reason=reason[:300] if action == "reject" else "",
            ),
            self._now(),
            expected=expected,
        )

    async def save_lesson(
        self, ctx: TenantContext, section_id: UUID, title: str, beats: Any
    ) -> Lesson:
        if not title.strip() or len(title) > 80:
            raise InvalidLearning("title")
        return await self.store.save_lesson(
            ctx, Lesson(self._ids(), section_id, title.strip(), check_beats(beats)), self._now()
        )
