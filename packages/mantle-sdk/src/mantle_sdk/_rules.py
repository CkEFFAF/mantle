"""Stop rules checked locally after every ``log`` (m32 §4.4, §7.2).

Rules come from the server (``GET /v1/research/stop-rules``) already resolved: a ``below_baseline``
rule carries the reproduced baseline's value at the step as ``target``. On a match the run ends with
``stopped_by_rule`` and ``StopRequested`` is raised so the script can save a checkpoint and exit.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from ._client import Client, StopRequested
from ._run import MantleError, metric_key


def matches(
    rule: Mapping[str, Any],
    step: int,
    values: Mapping[str, float],
    history: dict[str, list[tuple[int, float]]],
    parent: Any = None,
) -> str | None:
    """A short reason when the rule matches at this step, else None. ``parent(metric, step)`` gives references."""
    body = rule.get("rule", rule)
    metric = metric_key(str(body.get("metric", "")))
    if metric not in values:
        return None
    value = values[metric]
    op = body.get("op")
    if op == "nonfinite":
        return f"{metric} 出现非有限值（第 {step} 步）" if not math.isfinite(value) else None
    if not math.isfinite(value):
        return None
    at = body.get("at_step")
    if op == "below_value" and at == step and value < float(body["value"]):
        return f"{metric}={value:.4g} 低于 {float(body['value']):.4g}（第 {step} 步）"
    if (
        op == "below_baseline"
        and at == step
        and isinstance(body.get("target"), (int, float))
        and value < float(body["target"])
    ):
        return f"{metric}={value:.4g} 低于基线 {body.get('baseline')} 的 {float(body['target']):.4g}（第 {step} 步）"
    if op == "no_improve":
        patience = int(body.get("patience", 10))
        points = history.get(metric, [])
        if len(points) <= patience:
            return None
        best_before = max(v for _, v in points[:-patience])
        recent_best = max(v for _, v in points[-patience:])
        if recent_best > best_before:
            return None
        if body.get("and_below_parent_same_step") and parent is not None:
            reference = parent(metric, step)
            if reference is None or value >= reference:
                return None
        return f"{metric} 连续 {patience} 步没有提升（第 {step} 步）"
    return None


class StopRules:
    def __init__(self, run: Any, rules: list[dict[str, Any]]) -> None:
        self.run, self.rules = run, rules
        self.history: dict[str, list[tuple[int, float]]] = {}
        self._parent_cache: dict[tuple[str, int], float | None] = {}

    @classmethod
    def load(cls, run: Any, spec: Any) -> "StopRules":
        if isinstance(spec, list):
            return cls(run, [dict(r) for r in spec])
        if run.events is None:
            return cls(run, [])
        query = {"scope": run.events.scope}
        if run.variant_id:
            query["variant_id"] = run.variant_id
        try:
            status, reply = run._send("GET", "/v1/research/stop-rules?" + urlencode(query), None)
        except OSError:
            return cls(run, [])
        rules = reply if status == 200 and isinstance(reply, list) else []
        return cls(run, [r for r in rules if r.get("enabled", True)])

    def _parent(self, metric: str, step: int) -> float | None:
        key = (metric, step)
        if key not in self._parent_cache:
            value = None
            if self.run.variant_id:
                try:
                    value = Client(self.run._send).reference(self.run.variant_id, metric, step)
                except MantleError:
                    value = None
            self._parent_cache[key] = value
        return self._parent_cache[key]

    def check(self, run: Any, step: int, values: Mapping[str, float]) -> None:
        for key, value in values.items():
            if math.isfinite(value):
                self.history.setdefault(key, []).append((step, value))
        for rule in self.rules:
            reason = matches(rule, step, values, self.history, self._parent)
            if reason is None:
                continue
            note = f"规则 {rule.get('code', '')}：{reason}"
            try:
                run.finish(
                    status="stopped",
                    reason="stopped_by_rule",
                    note=note,
                    stop_rule_id=rule.get("id"),
                )
            except MantleError:
                pass
            raise StopRequested(rule)
