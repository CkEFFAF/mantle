"""Deterministic comparison boards and immutable snapshots (m32 §4.10–12)."""

import hashlib
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.experiments_protocol import ExperimentStore
from mantle.substrate.research_boards_protocol import (
    Board,
    BoardNotFound,
    BoardStore,
    InvalidBoard,
    Snapshot,
    SnapshotKind,
    check_metric_request,
)
from mantle.substrate.research_findings_protocol import FindingStore
from mantle.substrate.research_protocol import check_scope
from mantle.substrate.research_runs_protocol import RunInfo, RunInfoStore

from .archive import Archive
from .metric_names import value_of
from .noise import usual_steps

if TYPE_CHECKING:
    from mantle.substrate.research_results_protocol import ResultStore

type Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f]+$")]
# ``mean:a-b`` is the mean of the evaluations from step a to step b.
type Pick = Annotated[
    str,
    Field(pattern=r"^(latest|best_val|step:[0-9]{1,12}|mean:[0-9]{1,12}-[0-9]{1,12})$"),
]


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


class Row(Shape):
    kind: Literal["baseline", "run", "variant"]
    id: UUID
    label: Key
    pick: Pick = "latest"
    ours: bool = False


class Metric(Shape):
    key: Key
    label: Key
    goal: Literal["min", "max"] = "max"
    group: list[Key] = Field(default_factory=list, max_length=3)


class Spec(Shape):
    rows: list[Row] = Field(min_length=1, max_length=40)
    metrics: list[Metric] = Field(min_length=1, max_length=40)
    eval_set: Literal["val", "test"] = "val"


class Ref(Shape):
    variant: Key | None = None
    run: UUID | None = None
    baseline: Key | None = None
    pick: Pick = "latest"


class Tile(Shape):
    type: Literal["tile"]
    metric: Key
    run: Ref
    delta_vs: Literal["board_baseline"] | None = None


class Line(Shape):
    type: Literal["line"]
    metric: Key
    runs: list[Ref] = Field(min_length=1, max_length=8)
    baseline_curve: bool = False


class Bars(Shape):
    type: Literal["bars"]
    metric_prefix: Key
    keys: list[Key] = Field(min_length=1, max_length=20)
    runs: list[Ref] = Field(min_length=1, max_length=8)


class Table(Shape):
    type: Literal["table"]
    rows: list[Ref] = Field(min_length=1, max_length=40)
    metrics: list[Key] = Field(min_length=1, max_length=20)


class QueryWidget(BaseModel):
    """A composable query (m32 §4.20); validated in full by ``board_query.Query``."""

    model_config = ConfigDict(extra="allow", hide_input_in_errors=True, allow_inf_nan=False)
    type: Literal["query"]


class Definition(Shape):
    widgets: list[
        Annotated[Tile | Line | Bars | Table | QueryWidget, Field(discriminator="type")]
    ] = Field(min_length=1, max_length=16)


def _encode(obj: object) -> bytes:
    try:
        return json.dumps(
            obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    except (ValueError, TypeError, RecursionError):
        raise InvalidBoard("json") from None


def _number(raw: JsonValue | None) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (float, int)):
        return None
    try:
        return float(raw) if math.isfinite(raw) else None
    except OverflowError:
        return None


def _step(point: JsonValue | None) -> int | None:
    return point if type(point) is int and 0 <= point < 2**63 else None


def warnings(cells: tuple[JsonObject, ...]) -> list[str]:
    flags = []
    if any(c["value"] is None for c in cells):
        flags.append("missing_value")
    if len({c["eval_set"] for c in cells}) > 1:
        flags.append("mixed_eval_sets")
    if len({c["step"] for c in cells if c["step"] is not None}) > 1:
        flags.append("different_steps")
    if len({c["checkpoint_rule"] for c in cells}) > 1:
        flags.append("different_checkpoint_rules")
    if any(c["unfinished"] for c in cells):
        flags.append("unfinished_run")
        if any(c["reported"] for c in cells):
            flags.append("reported_with_unfinished")
    return flags


@dataclass
class Boards:
    store: BoardStore
    archive: Archive
    runs: RunInfoStore
    findings: FindingStore
    experiments: ExperimentStore
    ids: IdSource
    clock: Clock
    results: "ResultStore | None" = None

    async def curves(
        self, ctx: TenantContext, runs: Iterable[UUID], keys: list[str]
    ) -> dict[UUID, dict[str, list[tuple[int, float]]]]:
        """The evaluations of these runs, by run and metric."""
        return {
            run: {
                key: [(p.step, p.value) for p in line]
                for key, line in (await self.experiments.series(ctx, run, keys[:60], 1000)).items()
            }
            for run in dict.fromkeys(runs)
        }

    async def usual_steps(
        self, ctx: TenantContext, runs: Iterable[UUID], keys: list[str]
    ) -> dict[str, float]:
        """How far each metric usually moves between two evaluations of these runs."""
        return usual_steps((await self.curves(ctx, list(dict.fromkeys(runs))[:12], keys)).values())

    async def _run(self, ctx: TenantContext, scope: str, row: Row) -> RunInfo | None:
        if row.kind == "run":
            info = await self.runs.get(ctx, row.id)
            if info.variant_id is None:
                raise BoardNotFound
            variant_id = info.variant_id
        else:
            variant_id = row.id
        variant = await self.archive.store.get_variant(ctx, variant_id)
        if (await self.archive.store.get_idea(ctx, variant.idea_id)).scope_id != scope:
            raise BoardNotFound
        if row.kind == "run":
            return info
        # Experiment creation time is independent of later edits and outcome annotations.
        latest = await self.store.latest_run(ctx, scope, variant_id)
        if latest is None:
            return None
        info = await self.runs.get(ctx, latest)
        if info.variant_id != variant_id:
            raise BoardNotFound
        return info

    async def _row(
        self,
        ctx: TenantContext,
        scope: str,
        row: Row,
        idx: int,
        keys: list[str],
        evaluation: str,
        figure: bool,
    ) -> list[JsonObject]:
        values: dict[str, tuple[int | None, float | None]] = {}
        checkpoint: str = row.pick
        run_id = None
        baseline = None
        reported = False
        unfinished = False
        source_kind = "run"
        source_id = None
        series: dict[str, list[JsonValue]] = {}
        if row.kind == "baseline":
            baseline = await self.findings.get_baseline(ctx, row.id)
            if baseline.scope_id != scope:
                raise BoardNotFound
            run_id = baseline.run_id
            reported = baseline.source == "reported"
            source_kind = "baseline"
            source_id = baseline.id
            checkpoint = baseline.checkpoint_rule
            evaluation = baseline.eval_set
            values = {
                key: (baseline.step, _number(value_of(baseline.metrics, key))) for key in keys
            }
        elif (info := await self._run(ctx, scope, row)) is not None:
            run_id = info.experiment_id
            source_id = run_id
            experiment = await self.experiments.get(ctx, run_id)
            if experiment is None:
                raise BoardNotFound
            unfinished = experiment.status != "finished"
            if evaluation == "test":
                source_kind = "test_eval"
                source_id = None
                for ev in await self.findings.test_evals(ctx, info.variant_id):
                    if ev.run_id == run_id and ev.state == "done" and ev.superseded_by is None:
                        step = _step(ev.checkpoint.get("step"))
                        rule = ev.checkpoint.get("rule")
                        if row.pick.startswith("mean:"):
                            continue
                        if row.pick == "best_val" and rule != "best_val":
                            continue
                        if row.pick.startswith("step:") and step != int(row.pick[5:]):
                            continue
                        source_id = ev.id
                        checkpoint = str(rule)
                        values = {key: (step, _number(value_of(ev.metrics, key))) for key in keys}
                        break
            else:
                step = None
                if row.pick.startswith("step:"):
                    step = int(row.pick[5:])
                if row.pick == "best_val":
                    points = info.snapshot.get("checkpoints")
                    if isinstance(points, list):
                        step = next(
                            (
                                _step(p.get("step"))
                                for p in reversed(points)
                                if isinstance(p, dict) and p.get("kind") == "best_val"
                            ),
                            None,
                        )
                if row.pick.startswith("mean:"):
                    low, high = (int(n) for n in row.pick[5:].split("-"))
                    for key, curve in (
                        await self.experiments.series(ctx, run_id, keys, 1000)
                    ).items():
                        within = [p for p in curve if low <= p.step <= high]
                        if within:
                            mean = math.fsum(p.value for p in within) / len(within)
                            values[key] = (within[-1].step, _number(mean))
                elif step is not None or row.pick == "latest":
                    raw = await self.store.metric_values(ctx, scope, run_id, keys, step)
                    values = {k: (n, _number(v)) for k, (n, v) in raw.items()}
                    if figure:
                        curves = await self.experiments.series(ctx, run_id, keys, 399)
                        for key, curve in curves.items():
                            points_out: list[JsonValue] = [
                                [p.step, _number(p.value)]
                                for p in curve
                                if step is None or p.step <= step
                            ]
                            series[key] = points_out[:400]
        cells = []
        for col, key in enumerate(keys):
            n, v = values.get(key, (None, None))
            citation = baseline.code if baseline else (str(run_id) if run_id else "")
            cell: JsonObject = {
                "row": idx,
                "col": col,
                "metric": key,
                "step": n,
                "value": v,
                "source": {
                    "kind": source_kind,
                    "id": str(source_id) if source_id else None,
                    "step": n,
                    "metric": key,
                },
                "run_id": str(run_id) if run_id else None,
                "eval_set": evaluation,
                "reported": reported,
                "unfinished": unfinished,
                "checkpoint_rule": checkpoint,
                "citation": citation + (f"@{n}" if n is not None else ""),
            }
            if figure:
                cell["points"] = series.get(key, [])
            cells.append(cell)
        return cells

    async def cells(
        self, ctx: TenantContext, scope: str, spec: JsonObject, *, figure: bool = False
    ) -> tuple[JsonObject, ...]:
        check_scope(ctx, scope)
        if len(_encode(spec)) > 65536:
            raise InvalidBoard("spec")
        try:
            shape = Spec.model_validate(spec)
        except ValidationError:
            raise InvalidBoard("spec") from None
        keys = [m.key for m in shape.metrics]
        check_metric_request(keys, None)
        if len(set(keys)) != len(keys) or (figure and len(keys) * len(shape.rows) > 8):
            raise InvalidBoard("metrics")
        out = []
        for i, row in enumerate(shape.rows):
            out.extend(await self._row(ctx, scope, row, i, keys, shape.eval_set, figure))
        return tuple(out)

    async def _ref(self, ctx: TenantContext, scope: str, ref: Ref) -> Row:
        if sum(x is not None for x in (ref.variant, ref.run, ref.baseline)) != 1:
            raise InvalidBoard("reference")
        if ref.run:
            return Row(kind="run", id=ref.run, label=str(ref.run), pick=ref.pick)
        if ref.variant:
            _, var = await self.archive.resolve(ctx, ref.variant, scope)
            if var is not None:
                return Row(kind="variant", id=var.id, label=ref.variant, pick=ref.pick)
        if ref.baseline:
            for b in await self.findings.baselines(ctx, scope):
                if b.code == ref.baseline:
                    return Row(kind="baseline", id=b.id, label=b.code)
        raise BoardNotFound

    async def refresh(self, ctx: TenantContext, board: Board) -> JsonObject:
        scope = board.scope_id
        check_scope(ctx, scope)
        if len(_encode(board.definition)) > 65536:
            raise InvalidBoard("definition")
        try:
            layout = Definition.model_validate(board.definition)
        except ValidationError:
            raise InvalidBoard("widgets") from None
        widgets: list[JsonValue] = []
        baseline = None
        if board.baseline_id is not None:
            base = await self.findings.get_baseline(ctx, board.baseline_id)
            if base.scope_id != scope:
                raise BoardNotFound
            baseline = Row(kind="baseline", id=base.id, label=base.code)
        for widget in layout.widgets:
            if isinstance(widget, QueryWidget):
                from .board_query import run_query

                try:
                    widgets.append(
                        await run_query(
                            self, self.results, ctx, scope, widget.model_dump(mode="json")
                        )
                    )
                except ValidationError:
                    raise InvalidBoard("widgets") from None
                continue
            if isinstance(widget, Tile):
                refs, keys = [widget.run], [widget.metric]
            elif isinstance(widget, Table):
                refs, keys = widget.rows, widget.metrics
            elif isinstance(widget, Bars):
                refs, keys = widget.runs, [widget.metric_prefix + k for k in widget.keys]
            else:
                refs, keys = widget.runs, [widget.metric]
            rows = [await self._ref(ctx, scope, r) for r in refs]
            compare = (isinstance(widget, Tile) and widget.delta_vs is not None) or (
                isinstance(widget, Line) and widget.baseline_curve
            )
            if compare and baseline:
                rows.append(baseline)
            check_metric_request(keys, None)
            if len(set(keys)) != len(keys):
                raise InvalidBoard("keys")
            values = []
            for i, row in enumerate(rows):
                values.extend(
                    await self._row(ctx, scope, row, i, keys, "val", isinstance(widget, Line))
                )
            flags = warnings(tuple(values))
            payload: JsonObject = {
                "type": widget.type,
                "cells": list(values),
                "warnings": list(flags),
            }
            if compare and not baseline:
                payload["warnings"] = [*flags, "missing_baseline"]
            elif isinstance(widget, Tile) and compare:
                a, b = _number(values[0]["value"]), _number(values[1]["value"])
                payload["delta"] = _number(a - b) if a is not None and b is not None else None
            widgets.append(payload)
        return {"revision": board.revision, "widgets": widgets}

    async def save(self, ctx: TenantContext, board: Board, expected: int | None = None) -> Board:
        await self.refresh(ctx, board)
        return await self.store.save_board(ctx, board, self.clock.now(), expected=expected)

    async def freeze(
        self,
        ctx: TenantContext,
        scope: str,
        kind: SnapshotKind,
        spec: JsonObject,
        *,
        previous: Snapshot | None = None,
    ) -> Snapshot:
        values = await self.cells(ctx, scope, spec, figure=kind == "figure")
        digest = hashlib.sha256(_encode([kind, spec, values])).hexdigest()
        if previous:
            code = previous.code
        else:
            prefix: Literal["T", "G"] = "T" if kind == "table" else "G"
            number = await self.archive.store.next_code(ctx, scope, prefix)
            code = f"{prefix}-{number}"
        snap = Snapshot(
            self.ids(),
            scope,
            code,
            kind,
            spec,
            values,
            digest,
            {"kind": "user", "id": str(ctx.user_id)},
        )
        return await self.store.save_snapshot(
            ctx, snap, self.clock.now(), previous_id=previous.id if previous else None
        )

    async def status(self, ctx: TenantContext, snap: Snapshot) -> JsonObject:
        current = await self.cells(ctx, snap.scope_id, snap.spec, figure=snap.kind == "figure")
        changes: list[JsonValue] = [
            {"old": old, "new": new}
            for old, new in zip(snap.cells, current, strict=True)
            if old != new
        ]
        return {"stale": bool(changes), "changes": changes}
