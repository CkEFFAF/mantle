"""Structured run results (m32 §4.19): labelled arrays and tables, recorded at any axis position.

The platform does not know what a result means. An array has named axes with optional labels and
nested numeric values (a per-class vector, a confusion matrix, anything N-dimensional); a table has
columns and rows. ``at`` says where it was recorded (``{"epoch": 3}``, ``{"step": 1200}``, any axis).
"""

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type ResultKind = Literal["array", "table"]
KEY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./@%:-]{0,159}")
AXIS = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
MAX_CELLS = 250_000
MAX_ROWS = 10_000
MAX_BYTES = 4_194_304


class ResultNotFound(LookupError):
    pass


class InvalidResult(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class Result:
    id: UUID
    scope_id: str
    run_id: UUID
    key: str
    kind: ResultKind
    payload: JsonObject
    at: JsonObject = field(default_factory=dict)
    created_at: datetime | None = None

    @property
    def step(self) -> int | None:
        value = self.at.get("step")
        return value if isinstance(value, int) and not isinstance(value, bool) else None


def _shape(values: Any, depth: int) -> list[int]:
    if depth == 0:
        if (
            isinstance(values, bool)
            or not isinstance(values, int | float)
            or (isinstance(values, float) and not math.isfinite(values))
        ):
            if values is not None:
                raise InvalidResult("values")
        return []
    if not isinstance(values, list):
        raise InvalidResult("values")
    inner = [_shape(v, depth - 1) for v in values]
    if any(s != inner[0] for s in inner[1:]):
        raise InvalidResult("values")
    return [len(values), *(inner[0] if inner else [0] * (depth - 1))]


def check_result(result: Result) -> None:
    if not KEY.fullmatch(result.key) or result.kind not in ("array", "table"):
        raise InvalidResult("key")
    at: Any = result.at
    if not isinstance(at, dict) or len(at) > 8:
        raise InvalidResult("at")
    for name, value in at.items():
        if (
            not AXIS.fullmatch(str(name))
            or isinstance(value, bool)
            or not isinstance(value, int | float)
        ):
            raise InvalidResult("at")
        if (isinstance(value, float) and not math.isfinite(value)) or (
            name == "step" and (not isinstance(value, int) or not 0 <= value <= 2**63 - 1)
        ):
            raise InvalidResult("at")
    try:
        if len(json.dumps(at)) > 1024:
            raise InvalidResult("at")
    except ValueError:
        raise InvalidResult("at") from None
    payload: Any = result.payload
    if not isinstance(payload, dict):
        raise InvalidResult("payload")
    try:
        size = len(json.dumps(payload, allow_nan=False).encode())
    except (TypeError, ValueError, RecursionError):
        raise InvalidResult("payload") from None
    if size > MAX_BYTES:
        raise InvalidResult("payload")
    if result.kind == "array":
        if set(payload) - {"axes", "values", "meta"}:
            raise InvalidResult("payload")
        axes = payload.get("axes")
        if not isinstance(axes, list) or not 1 <= len(axes) <= 4:
            raise InvalidResult("axes")
        shape = _shape(payload.get("values"), len(axes))
        cells = 1
        for n in shape:
            cells *= n
        if cells > MAX_CELLS:
            raise InvalidResult("values")
        for axis, n in zip(axes, shape, strict=True):
            if not isinstance(axis, dict) or set(axis) - {"name", "labels"}:
                raise InvalidResult("axes")
            if not isinstance(axis.get("name"), str) or not AXIS.fullmatch(axis["name"]):
                raise InvalidResult("axes")
            labels = axis.get("labels")
            if labels is not None and (
                not isinstance(labels, list)
                or len(labels) != n
                or any(not isinstance(x, str) or len(x) > 120 for x in labels)
            ):
                raise InvalidResult("labels")
    else:
        if set(payload) - {"columns", "rows", "meta"}:
            raise InvalidResult("payload")
        columns, rows = payload.get("columns"), payload.get("rows")
        if (
            not isinstance(columns, list)
            or not 1 <= len(columns) <= 200
            or any(not isinstance(c, str) or not 1 <= len(c) <= 120 for c in columns)
            or len(set(columns)) != len(columns)
        ):
            raise InvalidResult("columns")
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise InvalidResult("rows")
        for row in rows:
            if not isinstance(row, list) or len(row) != len(columns):
                raise InvalidResult("rows")
            for cell in row:
                if cell is not None and not isinstance(cell, str | int | float | bool):
                    raise InvalidResult("rows")
                if isinstance(cell, float) and not math.isfinite(cell):
                    raise InvalidResult("rows")
                if isinstance(cell, str) and len(cell) > 2000:
                    raise InvalidResult("rows")
    meta = payload.get("meta")
    if meta is not None and not isinstance(meta, dict):
        raise InvalidResult("meta")


def describe(kind: str, shape: Any) -> JsonObject:
    """Axis names and sizes (arrays) or column names (tables), without the values."""
    if kind == "array" and isinstance(shape, list):
        return {
            "axes": [
                {
                    "name": a.get("name"),
                    "size": len(a["labels"]) if isinstance(a.get("labels"), list) else None,
                }
                for a in shape
                if isinstance(a, dict)
            ]
        }
    return {"columns": shape if isinstance(shape, list) else []}


class ResultStore(Protocol):
    async def add(self, ctx: TenantContext, results: list[Result], now: datetime) -> list[Result]:
        """Insert results for runs of the owner (ResultNotFound if a run is not theirs)."""
        ...

    async def for_runs(
        self, ctx: TenantContext, scope_id: str, run_ids: list[UUID], keys: list[str]
    ) -> list[Result]:
        """Results of these runs and keys in the project, oldest first."""
        ...

    async def catalog(self, ctx: TenantContext, scope_id: str) -> list[JsonObject]:
        """Each result key in the project: kind, runs, count, axes seen, last position."""
        ...
