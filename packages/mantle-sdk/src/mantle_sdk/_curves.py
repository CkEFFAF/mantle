"""``run metrics``: what runs logged, one row per step and one column per run and metric."""

from __future__ import annotations

import sys
from fnmatch import fnmatchcase
from typing import Any
from uuid import UUID

from ._client import Client, _q
from ._run import MantleError, metric_key

_AT_ONCE = 20
_COLUMNS = 60


def _keys(client: Client, run_id: str) -> list[dict[str, Any]]:
    return client._objects("GET", f"/v1/experiments/{run_id}/metrics")


def _run(client: Client, ref: str) -> tuple[str, list[dict[str, Any]]]:
    """A run id as it is; for a variant its latest run that logged anything."""
    try:
        run_id = str(UUID(ref))
    except ValueError:
        pass
    else:
        return run_id, _keys(client, run_id)
    variant_id = client.resolve(ref).get("variant_id")
    if not variant_id:
        raise MantleError(f"{ref!r} names an idea; give idea/variant or a run id")
    runs = client._objects("GET", "/v1/research/runs" + _q(variant_id=variant_id))
    # Run ids grow with time.
    for run_id in sorted((r["experiment_id"] for r in runs), reverse=True):
        keys = _keys(client, run_id)
        if keys:
            return run_id, keys
    raise MantleError(f"No run of {ref!r} has metrics yet")


def _wanted(name: str, patterns: list[str]) -> bool:
    """``mR@50`` is stored as ``mR_50`` by the SDK, and some scripts write ``mR_at_50``."""
    said = [p.replace("@", at) for p in patterns for at in ("_", "_at_")]
    return any(name == metric_key(p) or fnmatchcase(name, p) for p in said)


def show(
    client: Client, refs: list[str], patterns: list[str], *, last: int | None, as_json: bool
) -> Any:
    found = [(ref, *_run(client, ref)) for ref in refs]
    if not patterns:
        return [
            {
                "run": ref,
                "run_id": run_id,
                "metrics": [
                    {k: row[k] for k in ("key", "last_step", "last_value")} for row in keys
                ],
            }
            for ref, run_id, keys in found
        ]
    columns: list[tuple[str, str, dict[int, float]]] = []
    for ref, run_id, keys in found:
        names = [row["key"] for row in keys if _wanted(row["key"], patterns)]
        if not names:
            raise MantleError(f"{ref!r} has no metric like {', '.join(patterns)}")
        if len(columns) + len(names) > _COLUMNS:
            raise MantleError(f"More than {_COLUMNS} columns; narrow --key")
        for i in range(0, len(names), _AT_ONCE):
            path = f"/v1/experiments/{run_id}/series" + "?max_points=5000"
            path += "".join("&" + _q(key=name)[1:] for name in names[i : i + _AT_ONCE])
            for row in client._objects("GET", path):
                columns.append((ref, row["key"], dict(zip(row["steps"], row["values"]))))
    steps = sorted({step for _, _, values in columns for step in values})
    if last is not None:
        steps = steps[-last:] if last > 0 else []
    if as_json:
        return [
            {"run": ref, "key": key, "values": {str(s): v[s] for s in steps if s in v}}
            for ref, key, v in columns
        ]
    head = [key if len(refs) == 1 else f"{ref}:{key}" for ref, key, _ in columns]
    print("\t".join(["step", *head]))
    for step in steps:
        cells = [format(v[step], ".6g") if step in v else "" for _, _, v in columns]
        print("\t".join([str(step), *cells]))
    sys.stdout.flush()
    return 0
