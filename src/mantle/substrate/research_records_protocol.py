"""Experiment-record templates and inheritance (m32 §4.16; owner 2026-12-20).

Most parameters and metrics are shared across variants; only a few differ. So:
- a **record template** (metrics to show, primary metric, baselines, figures, pinned params) is
  set for the project and only adjusted by ideas and variants (merge, with ``remove``);
- a variant with ``inherit_config`` stores only its overrides; its effective config is the
  parent's effective config with the overrides merged in (``null`` removes a key).
"""

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .research_protocol import InvalidResearch, check_scope

TIERS = ("main", "target", "locate", "guard")
type Subject = Literal["project", "idea", "variant"]
SPEC_KEYS = frozenset(
    {"metrics", "primary", "baselines", "figures", "params", "remove", "eval_set", "score"}
)


class ExpRecordNotFound(LookupError):
    pass


class ExpRecordConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("version_conflict")
        self.current = current


class InvalidExpRecord(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class ExpRecord:
    scope_id: str
    subject: Subject
    subject_id: UUID | None
    spec: JsonObject = field(default_factory=dict)
    inherit_config: bool = False
    version: int = 1
    notes: JsonObject = field(default_factory=dict)
    """Why the variant exists and what came of it: rationale, decided_from, hypothesis, analysis."""
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Scoring:
    """The owner's ranking for every project (0024 §3.2): kinds of metrics and what a mean counts."""

    score: JsonObject
    version: int = 1


def subject_key(
    ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
) -> str:
    try:
        check_scope(ctx, scope_id)
    except InvalidResearch:
        raise ExpRecordNotFound from None
    if subject == "project" and subject_id is None:
        return "project"
    if subject in ("idea", "variant") and isinstance(subject_id, UUID):
        return str(subject_id)
    raise InvalidExpRecord("subject")


def check_spec(spec: JsonObject) -> None:
    if set(spec) - SPEC_KEYS:
        raise InvalidExpRecord("spec")
    if len(json.dumps(spec)) > 16384:
        raise InvalidExpRecord("spec")
    metrics: Any = spec.get("metrics", [])
    if not isinstance(metrics, list) or len(metrics) > 20:
        raise InvalidExpRecord("metrics")
    for m in metrics:
        if (
            not isinstance(m, dict)
            or not isinstance(m.get("key"), str)
            or not 0 < len(m["key"]) <= 160
        ):
            raise InvalidExpRecord("metrics")
        if m.get("goal", "max") not in ("max", "min") or m.get("pick", "latest") not in (
            "latest",
            "best_val",
        ):
            raise InvalidExpRecord("metrics")
        if "tier" in m and m["tier"] not in TIERS:
            raise InvalidExpRecord("tier")
        _bounds(m, "metrics")
        if not isinstance(m.get("why", ""), str) or len(m.get("why", "")) > 200:
            raise InvalidExpRecord("metrics")
    for key in ("baselines", "params", "remove"):
        value: Any = spec.get(key, [])
        if (
            not isinstance(value, list)
            or len(value) > 40
            or any(not isinstance(v, str) or len(v) > 160 for v in value)
        ):
            raise InvalidExpRecord(key)
    figures: Any = spec.get("figures", [])
    if (
        not isinstance(figures, list)
        or len(figures) > 6
        or any(not isinstance(f, dict) or f.get("kind") not in ("curve", "bars") for f in figures)
    ):
        raise InvalidExpRecord("figures")
    if spec.get("primary") is not None and not isinstance(spec.get("primary"), str):
        raise InvalidExpRecord("primary")
    if spec.get("eval_set", "val") not in ("val", "test"):
        raise InvalidExpRecord("eval_set")
    if spec.get("score") is not None:
        _score(spec["score"])


def _score(said: Any) -> None:
    """How a variant is scored on the whole (0024 §3.2): kinds of metrics, the weightiest first,
    how often a mean counts, and the metric that must be above its bound before anything counts. ``few``: a part of
    that metric with no more samples than this counts at the gate as in its best evaluation, once
    it was above zero. What it is worth comes from the parts the run reported (``parts/KEY``).
    A project that gives only its gate follows the owner's ranking for every project."""
    if not isinstance(said, dict) or set(said) - {"order", "mean", "weights", "levels", "gate"}:
        raise InvalidExpRecord("score")
    gate = said.get("gate")
    if "order" in said or gate is None:
        check_scoring({k: v for k, v in said.items() if k != "gate"})
    elif len(said) > 1:
        raise InvalidExpRecord("score")
    if gate is not None:
        if (
            not isinstance(gate, dict)
            or set(gate) - {"key", "min", "label", "few"}
            or not isinstance(gate.get("key"), str)
            or not 0 < len(gate["key"]) <= 160
            or "min" not in gate
            or not isinstance(gate.get("label", ""), str)
            or len(gate.get("label", "")) > 40
            or type(gate.get("few", 0)) is not int
            or not 0 <= gate.get("few", 0) <= 1000
        ):
            raise InvalidExpRecord("score")
        _bounds(gate, "score")


def _tables(tables: Any) -> None:
    """How metrics are laid out side by side (0024 §2.3): ``[{name, parts: [{name, rows: [{key,
    label}]}]}]``. A key is a metric, or a row of them that differ in @K only (``mRecall@K obj``).
    For a table in a paper (§2.5) a part may have a heading ``over`` it, and a row a short name
    ``leaf`` and the ``ks`` that are shown unless somebody chooses otherwise; ``digits`` of a table are its decimals."""

    def text(value: Any, most: int = 40) -> bool:
        return isinstance(value, str) and 0 < len(value) <= most

    def named(items: Any, need: str, more: set[str]) -> bool:
        return (
            isinstance(items, list)
            and 0 < len(items) <= 12
            and all(
                isinstance(i, dict) and {"name", need} <= set(i) <= {"name", need, *more}
                for i in items
            )
            and all(text(i["name"]) and text(i.get("over", "-")) for i in items)
            and all(type(i.get("digits", 2)) is int and 0 <= i.get("digits", 2) <= 4 for i in items)
            and len({i["name"] for i in items}) == len(items)
        )

    def row(value: Any) -> bool:
        ks = value.get("ks", []) if isinstance(value, dict) else None
        return (
            isinstance(ks, list)
            and len(ks) <= 10
            and all(type(k) is int and 0 < k <= 100_000 for k in ks)
            and set(value) <= {"key", "label", "leaf", "ks"}
            and text(value.get("key"), 160)
            and text(value.get("label", "-"))
            and text(value.get("leaf", "-"))
        )

    if tables == []:
        return
    if not named(tables, "parts", {"digits"}) or any(
        not named(t["parts"], "rows", {"over"})
        or any(
            not isinstance(p["rows"], list)
            or not 0 < len(p["rows"]) <= 40
            or not all(row(r) for r in p["rows"])
            for p in t["parts"]
        )
        for t in tables
    ):
        raise InvalidExpRecord("tables")


LEVELS = ("key", "normal", "minor", "off")


def check_scoring(said: Any) -> None:
    """``weights``: what each kind of ``order`` is worth in percent, together 100. Without it the
    place decides. ``levels``: how much one metric, or a row of them that differ in @K only
    (``SGcls wo@K``), matters inside its kind."""
    if not isinstance(said, dict) or set(said) - {"order", "mean", "weights", "levels", "tables"}:
        raise InvalidExpRecord("score")
    if "tables" in said:
        _tables(said["tables"])
    levels = said.get("levels", {})
    if (
        not isinstance(levels, dict)
        or len(levels) > 200
        or any(not isinstance(k, str) or not 0 < len(k) <= 160 for k in levels)
        or any(v not in LEVELS for v in levels.values())
        # The table takes 8192 bytes for the whole ranking.
        or len(json.dumps(said, ensure_ascii=False).encode()) > 8000
    ):
        raise InvalidExpRecord("score")
    order, mean, weights = said.get("order"), said.get("mean", 1), said.get("weights")
    if (
        not isinstance(order, list)
        or not 0 < len(order) <= 20
        or any(not isinstance(k, str) or not 0 < len(k) <= 80 for k in order)
        or len({k.lower() for k in order}) != len(order)
        or type(mean) not in (int, float)
        or not 1 <= mean <= 10
    ):
        raise InvalidExpRecord("score")
    if "weights" in said and (
        not isinstance(weights, list)
        or len(weights) != len(order)
        or any(type(w) not in (int, float) or not 0 < w <= 100 for w in weights)
        or abs(sum(weights) - 100) > 0.5
    ):
        raise InvalidExpRecord("score")


NOTE_LIMITS = {"rationale": 2000, "hypothesis": 1000, "analysis": 4000}
EXPECT = ("up", "down", "flat", "hold")
"""Better, worse, unchanged, not worse. Better follows the goal of the metric (0025)."""
DECISIONS = ("keep", "drop", "retest", "combine")


def check_expect(expect: Any) -> None:
    """``{metric: "up"}`` or ``{metric: {dir, role, min, max, against, why}}``."""
    if not isinstance(expect, dict) or len(expect) > 20:
        raise InvalidExpRecord("expect")
    for key, said in expect.items():
        if not 0 < len(key) <= 160:
            raise InvalidExpRecord("expect")
        if not isinstance(said, dict):
            if said not in EXPECT:
                raise InvalidExpRecord("expect")
            continue
        if (
            set(said) - {"dir", "role", "min", "max", "against", "why"}
            or not set(said) & {"dir", "min", "max"}
            or said.get("dir", "up") not in EXPECT
            or said.get("role", "main") not in TIERS
            or any(
                not isinstance(said.get(k, ""), str) or len(said.get(k, "")) > limit
                for k, limit in (("against", 16), ("why", 200))
            )
        ):
            raise InvalidExpRecord("expect")
        _bounds(said, "expect")


def _bounds(said: JsonObject, field: str) -> None:
    for key in ("min", "max"):
        value = said.get(key)
        if key in said and (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            raise InvalidExpRecord(field)


def check_notes(notes: JsonObject) -> None:
    if len(json.dumps(notes, ensure_ascii=False).encode()) > 16384:
        raise InvalidExpRecord("notes")
    if set(notes) - {*NOTE_LIMITS, "decided_from", "expect", "expect_late", "decision"}:
        raise InvalidExpRecord("notes")
    for key, limit in NOTE_LIMITS.items():
        value = notes.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            raise InvalidExpRecord(key)
    refs: Any = notes.get("decided_from", [])
    if not isinstance(refs, list) or len(refs) > 10:
        raise InvalidExpRecord("decided_from")
    for ref in refs:
        if (
            not isinstance(ref, dict)
            or ref.get("kind")
            not in ("finding", "message", "doc", "run", "variant", "report", "claim", "paper")
            or not isinstance(ref.get("id") or ref.get("key"), str)
        ):
            raise InvalidExpRecord("decided_from")
    check_expect(notes.get("expect", {}))
    if not isinstance(notes.get("expect_late", False), bool):
        raise InvalidExpRecord("expect")
    decision: Any = notes.get("decision", {"do": "keep"})
    if (
        not isinstance(decision, dict)
        or set(decision) - {"do", "why"}
        or decision.get("do") not in DECISIONS
        or not isinstance(decision.get("why", ""), str)
        or len(decision.get("why", "")) > 300
    ):
        raise InvalidExpRecord("decision")


class ExpRecordStore(Protocol):
    async def get(
        self, ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> ExpRecord | None:
        """None means no template. Missing project or mismatched subject raises ExpRecordNotFound."""
        ...

    async def save(
        self, ctx: TenantContext, record: ExpRecord, now: datetime, *, expected: int | None = None
    ) -> ExpRecord:
        """Insert (expected None, fails if present) or update at ``expected`` version."""
        ...

    async def many(
        self, ctx: TenantContext, scope_id: str, subject_ids: list[UUID]
    ) -> list[ExpRecord]:
        """Records of these ideas / variants in one go (for lineages)."""
        ...

    async def scoring(self, ctx: TenantContext) -> Scoring | None:
        """The ranking that every project follows unless it has its own."""
        ...

    async def metric_names(self, ctx: TenantContext) -> list[str]:
        """Names of the metrics in the owner's latest experiments, whatever the project."""
        ...

    async def save_scoring(
        self, ctx: TenantContext, score: JsonObject, now: datetime, *, expected: int | None = None
    ) -> Scoring:
        """Insert (expected None, fails if present) or update at ``expected`` version."""
        ...
