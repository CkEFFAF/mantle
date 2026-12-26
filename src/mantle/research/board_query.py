"""Composable board queries (m32 §4.20): rows → metrics → point → transforms → view.

One query shape serves every widget and every domain. Nothing here knows what a metric means:

- **rows**: explicit references (``idea/variant``, run UUID, baseline code) and/or every variant
  of an idea; each variant's latest run, or every run (for seeds and repeats).
- **metrics**: keys or shell-style patterns (``val/*/R@*``), expanded against the runs' keys;
  or ``result``: a labelled array / table key from the structured results.
- **point**: the whole series, the last value, the best step of a metric, or the step where any
  axis (``epoch``, ``step``, samples …) has a value. Each row may override its point.
- **transforms** (in order): aggregate rows of the same variant (mean, std, min, max, n), delta or
  ratio against a reference row with grades, sort, top-k; for arrays normalise by row / column /
  all, difference against a reference row, top-k cells.
- **view** and **encode** are passed through for the client (table, line, bar, scatter, heatmap,
  tile, text) — the same frame can be shown any way.

Deterministic: the same inputs give the same output; no model calls.
"""

from __future__ import annotations

import fnmatch
import math
import statistics
from typing import TYPE_CHECKING, Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_boards_protocol import BoardNotFound, InvalidBoard

from .metric_names import value_of
from .records import grade

if TYPE_CHECKING:
    from mantle.substrate.research_results_protocol import ResultStore

    from .boards import Boards

type Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f]+$")]
MAX_RUNS = 60
MAX_KEYS = 60


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


class Point(Shape):
    mode: Literal["series", "last", "best", "at"] = "last"
    axis: Key = "step"
    value: float | None = None
    by: Key | None = None
    goal: Literal["max", "min"] = "max"


class RowRef(Shape):
    variant: Key | None = None
    run: UUID | None = None
    baseline: Key | None = None
    label: Key | None = None
    point: Point | None = None


class Select(Shape):
    rows: list[RowRef] = Field(default_factory=list, max_length=40)
    idea: Key | None = None
    """Every variant of this idea (slug)."""
    runs: Literal["latest", "all"] = "latest"


type Aggregate = Literal["mean", "std", "min", "max", "n"]
DEFAULT_FNS: tuple[Aggregate, ...] = ("mean", "std", "n")


class Transform(Shape):
    op: Literal["aggregate", "delta", "ratio", "sort", "top", "normalize", "diff", "top_cells"]
    fn: list[Aggregate] = Field(default_factory=lambda: list(DEFAULT_FNS))
    ref: int | Literal["first", "parent"] = "first"
    by: Key | None = None
    desc: bool = True
    n: int = Field(default=10, ge=1, le=200)
    axis: Literal["row", "column", "all"] = "row"
    goals: dict[str, Literal["max", "min"]] = Field(default_factory=dict, max_length=60)


class Query(Shape):
    type: Literal["query"] = "query"
    title: Key | None = None
    view: Literal["table", "line", "bar", "scatter", "heatmap", "tile", "text"] = "table"
    select: Select
    metrics: list[Key] = Field(default_factory=list, max_length=MAX_KEYS)
    result: Key | None = None
    point: Point = Field(default_factory=Point)
    eval_set: Literal["val", "test"] = "val"
    transforms: list[Transform] = Field(default_factory=list, max_length=8)
    encode: dict[str, JsonValue] = Field(default_factory=dict, max_length=16)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


class _Row:
    __slots__ = (
        "label",
        "variant_id",
        "parent_id",
        "run_id",
        "baseline",
        "point",
        "values",
        "at",
        "runs",
        "grades",
    )

    def __init__(
        self,
        label: str,
        variant_id: UUID | None,
        parent_id: UUID | None,
        run_id: UUID | None,
        point: Point | None,
        baseline: Any = None,
    ) -> None:
        self.label, self.variant_id, self.parent_id = label, variant_id, parent_id
        self.run_id, self.point, self.baseline = run_id, point, baseline
        self.values: dict[str, float | None] = {}
        self.at: dict[str, float | None] = {}
        self.runs = 1
        self.grades: dict[str, Any] = {}


async def _rows(boards: Boards, ctx: TenantContext, scope: str, q: Query) -> list[_Row]:
    archive = boards.archive.store
    rows: list[_Row] = []

    async def variant_rows(variant: Any, label: str, point: Point | None) -> None:
        if q.select.runs == "all":
            infos = await boards.runs.for_variant(ctx, variant.id)
            for i, info in enumerate(infos):
                rows.append(
                    _Row(
                        f"{label} #{i + 1}",
                        variant.id,
                        variant.parent_id,
                        info.experiment_id,
                        point,
                    )
                )
            if not infos:
                rows.append(_Row(label, variant.id, variant.parent_id, None, point))
        else:
            run = await boards.store.latest_run(ctx, scope, variant.id)
            rows.append(_Row(label, variant.id, variant.parent_id, run, point))

    for ref in q.select.rows:
        if sum(x is not None for x in (ref.variant, ref.run, ref.baseline)) != 1:
            raise InvalidBoard("reference")
        if ref.run is not None:
            info = await boards.runs.get(ctx, ref.run)
            if info.variant_id is None:
                raise BoardNotFound
            variant = await archive.get_variant(ctx, info.variant_id)
            if (await archive.get_idea(ctx, variant.idea_id)).scope_id != scope:
                raise BoardNotFound
            rows.append(
                _Row(
                    ref.label or f"{variant.slug}@{str(ref.run)[:8]}",
                    variant.id,
                    variant.parent_id,
                    ref.run,
                    ref.point,
                )
            )
        elif ref.variant is not None:
            _, resolved = await boards.archive.resolve(ctx, ref.variant, scope)
            if resolved is None:
                raise BoardNotFound
            await variant_rows(resolved, ref.label or ref.variant, ref.point)
        else:
            found = [
                b for b in await boards.findings.baselines(ctx, scope) if b.code == ref.baseline
            ]
            if not found:
                raise BoardNotFound
            b = found[0]
            rows.append(
                _Row(ref.label or f"{b.code} {b.method}", None, None, b.run_id, ref.point, b)
            )
    if q.select.idea:
        ideas = [i for i in await archive.ideas(ctx, scope) if i.slug == q.select.idea]
        if not ideas:
            raise BoardNotFound
        for variant in await archive.variants(ctx, ideas[0].id):
            await variant_rows(variant, f"{q.select.idea}/{variant.slug}", None)
    if not rows:
        raise InvalidBoard("rows")
    if sum(1 for r in rows if r.run_id) > MAX_RUNS:
        raise InvalidBoard("rows")
    return rows


async def _keys(
    boards: Boards, ctx: TenantContext, rows: list[_Row], patterns: list[str]
) -> list[str]:
    if not any(ch in p for p in patterns for ch in "*?["):
        return list(dict.fromkeys(patterns))
    known: list[str] = []
    for r in rows:
        if r.run_id:
            known += [k.key for k in await boards.experiments.keys(ctx, r.run_id)]
    known = sorted(set(known))
    out: list[str] = []
    for p in patterns:
        out += (
            [k for k in known if fnmatch.fnmatchcase(k, p)] if any(c in p for c in "*?[") else [p]
        )
    out = list(dict.fromkeys(out))
    if len(out) > MAX_KEYS:
        raise InvalidBoard("metrics")
    return out


async def _step_for(
    boards: Boards, ctx: TenantContext, run_id: UUID, point: Point
) -> int | None | Literal["missing"]:
    """The step a point refers to; None = latest."""
    if point.mode == "last" or point.mode == "series":
        return None
    if point.mode == "best":
        if not point.by:
            raise InvalidBoard("point")
        for k in await boards.experiments.keys(ctx, run_id):
            if k.key == point.by:
                return k.max_step if point.goal == "max" else k.min_step
        return "missing"
    if point.value is None:
        raise InvalidBoard("point")
    if point.axis == "step":
        return int(point.value)
    curve = (await boards.experiments.series(ctx, run_id, [point.axis], 4000)).get(point.axis, [])
    for p in curve:
        if _num(p.value) is not None and abs(p.value - point.value) < 1e-9:
            return p.step
    return "missing"


async def _scalars(
    boards: Boards, ctx: TenantContext, scope: str, q: Query, rows: list[_Row], keys: list[str]
) -> dict[str, Any]:
    series_out: list[Any] = []
    for r in rows:
        point = r.point or q.point
        if r.baseline is not None:
            r.values = {k: _num(value_of(r.baseline.metrics, k)) for k in keys}
            r.at = {"step": r.baseline.step}
            continue
        if r.run_id is None:
            r.values = dict.fromkeys(keys)
            continue
        if point.mode == "series":
            wanted = list(dict.fromkeys([*keys, *([point.axis] if point.axis != "step" else [])]))
            curves = await boards.experiments.series(ctx, r.run_id, wanted, 1000)
            axis = (
                {p.step: p.value for p in curves.get(point.axis, [])}
                if point.axis != "step"
                else None
            )
            for k in keys:
                pts = [
                    [p.step if axis is None else axis.get(p.step), _num(p.value)]
                    for p in curves.get(k, [])
                ]
                series_out.append(
                    {
                        "label": r.label,
                        "run_id": str(r.run_id),
                        "metric": k,
                        "points": [x for x in pts if x[0] is not None],
                    }
                )
            continue
        step = await _step_for(boards, ctx, r.run_id, point)
        if step == "missing":
            r.values = dict.fromkeys(keys)
            continue
        raw = await boards.store.metric_values(ctx, scope, r.run_id, keys, step)
        r.values = {k: _num(raw[k][1]) if k in raw else None for k in keys}
        steps = {raw[k][0] for k in raw}
        r.at = {"step": steps.pop() if len(steps) == 1 else None}
        if point.mode == "at" and point.axis != "step":
            r.at[point.axis] = point.value
    if q.point.mode == "series" and not any(r.point and r.point.mode != "series" for r in rows):
        return {"kind": "series", "axis": q.point.axis, "series": series_out}
    usual: dict[str, float] = {}
    if any(t.op in ("delta", "ratio") for t in q.transforms):
        usual = await boards.usual_steps(ctx, [r.run_id for r in rows if r.run_id], keys)
    for t in q.transforms:
        rows = _apply(t, rows, keys, usual)
    return {
        "kind": "frame",
        "columns": keys,
        "rows": [
            {
                "label": r.label,
                "run_id": str(r.run_id) if r.run_id else None,
                "variant_id": str(r.variant_id) if r.variant_id else None,
                "runs": r.runs,
                "at": r.at,
                "values": r.values,
                "grades": r.grades,
            }
            for r in rows
        ],
    }


def _apply(t: Transform, rows: list[_Row], keys: list[str], usual: dict[str, float]) -> list[_Row]:
    if t.op == "aggregate":
        groups: dict[Any, list[_Row]] = {}
        for r in rows:
            groups.setdefault(r.variant_id or r.label, []).append(r)
        out = []
        for members in groups.values():
            head = members[0]
            agg = _Row(head.label.split(" #")[0], head.variant_id, head.parent_id, None, None)
            agg.runs = len(members)
            for k in keys:
                vals = [v for m in members if (v := m.values.get(k)) is not None]
                for fn in t.fn:
                    name = k if fn == "mean" else f"{k}:{fn}"
                    agg.values[name] = (
                        (
                            statistics.fmean(vals)
                            if fn == "mean"
                            else statistics.stdev(vals)
                            if fn == "std" and len(vals) > 1
                            else 0.0
                            if fn == "std"
                            else min(vals)
                            if fn == "min"
                            else max(vals)
                            if fn == "max"
                            else float(len(vals))
                        )
                        if vals or fn == "n"
                        else None
                    )
            out.append(agg)
        return out
    if t.op in ("delta", "ratio"):
        by_variant = {r.variant_id: r for r in rows if r.variant_id}
        for i, r in enumerate(rows):
            ref = (
                (by_variant.get(r.parent_id) if r.parent_id else None)
                if t.ref == "parent"
                else rows[0]
                if t.ref == "first"
                else rows[t.ref]
                if isinstance(t.ref, int) and 0 <= t.ref < len(rows)
                else None
            )
            if ref is None or ref is r:
                continue
            for k in keys:
                a, b = r.values.get(k), ref.values.get(k)
                if a is None or b is None:
                    continue
                if t.op == "ratio":
                    r.values[f"{k}:ratio"] = a / b if b else None
                    continue
                sign = 1 if t.goals.get(k, "max") == "max" else -1
                r.values[f"{k}:delta"] = a - b
                r.grades[k] = dict(grade((a - b) * sign, b, {"key": k}, usual.get(k)))
        return rows
    if t.op == "sort":
        key = t.by or (keys[0] if keys else None)
        if key is None:
            return rows
        present = [r for r in rows if r.values.get(key) is not None]
        missing = [r for r in rows if r.values.get(key) is None]
        return sorted(present, key=lambda r: r.values[key] or 0.0, reverse=t.desc) + missing
    if t.op == "top":
        return rows[: t.n]
    return rows


def _matrix_op(t: Transform, values: Any, ref: Any) -> Any:
    if t.op == "normalize":
        if not isinstance(values, list) or not values or not isinstance(values[0], list):
            total = sum(v for v in values if v is not None) if isinstance(values, list) else 0
            return [v / total if v is not None and total else v for v in values]
        if t.axis == "row":
            return [
                [
                    v / s if v is not None and (s := sum(x for x in row if x is not None)) else v
                    for v in row
                ]
                for row in values
            ]
        if t.axis == "column":
            sums = [
                sum(row[j] for row in values if row[j] is not None) for j in range(len(values[0]))
            ]
            return [
                [v / sums[j] if v is not None and sums[j] else v for j, v in enumerate(row)]
                for row in values
            ]
        total = sum(v for row in values for v in row if v is not None)
        return [[v / total if v is not None and total else v for v in row] for row in values]
    if t.op == "diff" and ref is not None:

        def sub(a: Any, b: Any) -> Any:
            if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
                return [sub(x, y) for x, y in zip(a, b, strict=True)]
            return a - b if isinstance(a, int | float) and isinstance(b, int | float) else None

        return sub(values, ref)
    return values


def _top_cells(payload: dict[str, Any], n: int, desc: bool) -> list[Any]:
    values: Any = payload.get("values")
    axes: Any = payload.get("axes") or []
    cells: list[tuple[float, list[int]]] = []

    def walk(v: Any, idx: list[int]) -> None:
        if isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, [*idx, i])
        elif isinstance(v, int | float) and not (len(idx) == 2 and idx[0] == idx[1]):
            cells.append((float(v), idx))

    walk(values, [])
    cells.sort(key=lambda c: c[0], reverse=desc)

    def label(axis: int, i: int) -> str:
        labels = (
            axes[axis].get("labels") if axis < len(axes) and isinstance(axes[axis], dict) else None
        )
        return str(labels[i]) if isinstance(labels, list) and i < len(labels) else str(i)

    return [
        {"value": v, "index": idx, "labels": [label(a, i) for a, i in enumerate(idx)]}
        for v, idx in cells[:n]
    ]


async def _results(
    boards: Boards, results: ResultStore, ctx: TenantContext, scope: str, q: Query, rows: list[_Row]
) -> dict[str, Any]:
    assert q.result is not None
    runs = [r.run_id for r in rows if r.run_id]
    found = await results.for_runs(ctx, scope, runs, [q.result]) if runs else []
    picked: list[dict[str, Any]] = []
    for r in rows:
        point = r.point or q.point
        mine = [x for x in found if x.run_id == r.run_id]
        if point.mode == "at":
            mine = [x for x in mine if _num(x.at.get(point.axis)) == point.value]
        if point.mode != "series":
            mine = mine[-1:]
        for x in mine:
            picked.append(
                {
                    "label": r.label,
                    "run_id": str(r.run_id),
                    "at": dict(x.at),
                    "kind": x.kind,
                    "payload": dict(x.payload),
                }
            )
    for t in q.transforms:
        if t.op in ("normalize", "diff"):
            ref = None
            if t.op == "diff" and picked:
                idx = t.ref if isinstance(t.ref, int) else 0
                ref = picked[idx]["payload"].get("values") if 0 <= idx < len(picked) else None
            for item in picked:
                payload: Any = item["payload"]
                if item["kind"] == "array":
                    payload["values"] = _matrix_op(t, payload["values"], ref)
        elif t.op == "top_cells":
            for item in picked:
                if item["kind"] == "array":
                    item["top"] = _top_cells(item["payload"], t.n, t.desc)
        elif t.op == "sort":
            for item in picked:
                payload = item["payload"]
                if item["kind"] == "table" and t.by in payload.get("columns", []):
                    col = payload["columns"].index(t.by)
                    payload["rows"] = sorted(
                        payload["rows"],
                        key=lambda row: (
                            row[col] is None,
                            row[col] if isinstance(row[col], int | float) else 0,
                        ),
                        reverse=t.desc,
                    )
        elif t.op == "top":
            for item in picked:
                if item["kind"] == "table":
                    item["payload"]["rows"] = item["payload"]["rows"][: t.n]
    return {"kind": "results", "key": q.result, "items": picked}


async def run_query(
    boards: Boards,
    results: ResultStore | None,
    ctx: TenantContext,
    scope: str,
    spec: JsonObject | Query,
) -> dict[str, Any]:
    q = spec if isinstance(spec, Query) else Query.model_validate(spec)
    rows = await _rows(boards, ctx, scope, q)
    if q.result:
        if results is None:
            raise InvalidBoard("result")
        data = await _results(boards, results, ctx, scope, q, rows)
    else:
        if not q.metrics:
            raise InvalidBoard("metrics")
        keys = await _keys(boards, ctx, rows, list(q.metrics))
        data = await _scalars(boards, ctx, scope, q, rows, keys)
    return {"view": q.view, "title": q.title, "encode": dict(q.encode), **data}


async def catalog(
    boards: Boards, results: ResultStore | None, ctx: TenantContext, scope: str
) -> dict[str, Any]:
    """What a board can draw from in this project: scalar keys (with how many runs have them),
    keys usable as axes, and structured result keys."""
    archive = boards.archive.store
    metrics: dict[str, dict[str, Any]] = {}
    runs = 0
    for idea in await archive.ideas(ctx, scope):
        for variant in await archive.variants(ctx, idea.id):
            for info in (await boards.runs.for_variant(ctx, variant.id))[-5:]:
                if runs >= 200:
                    break
                runs += 1
                for k in await boards.experiments.keys(ctx, info.experiment_id):
                    m = metrics.setdefault(
                        k.key, {"key": k.key, "runs": 0, "last_step": 0, "integer": True}
                    )
                    m["runs"] += 1
                    m["last_step"] = max(m["last_step"], k.last_step)
                    m["integer"] = (
                        m["integer"]
                        and float(k.last_value).is_integer()
                        and float(k.min_value).is_integer()
                    )
    axes = [
        "step",
        *sorted(
            k
            for k, m in metrics.items()
            if m["integer"]
            and m["key"].split("/")[-1]
            in ("epoch", "ep", "iter", "iteration", "samples", "tokens", "images", "round")
        ),
    ]
    axes += sorted(k for k, m in metrics.items() if m["integer"] and k not in axes)[:20]
    return {
        "metrics": sorted(metrics.values(), key=lambda m: m["key"]),
        "axes": list(dict.fromkeys(axes)),
        "results": await results.catalog(ctx, scope) if results else [],
        "runs_scanned": runs,
    }
