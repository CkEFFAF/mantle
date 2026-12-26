"""Bot tools that read the owner's experiments (focus F-03, M7-03).

``experiments.compare``, ``experiments.best`` and ``experiments.curve`` answer questions
such as "which run was best?" from stored metrics without asking the user. Best values are
exact (taken over every logged point); a metric's goal is the caller's, or inferred from
its name: losses, errors and distances go down, everything else up.
"""

import json
import re
from collections.abc import Mapping
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.substrate.experiments_protocol import (
    PROJECT,
    STATUSES,
    Experiment,
    ExperimentNotFound,
    ExperimentStore,
    MetricKey,
)

from .tools import Tool, ToolContext, ToolError, ToolResult


def _line(found: Experiment) -> str:
    shown = ", ".join(
        f"{key}={value:.4g}" if isinstance(value, float) else f"{key}={value}"
        for key, value in list(found.summary.items())[:8]
    )
    ended = f", ended {found.finished_at:%Y-%m-%d %H:%M}" if found.finished_at else ""
    return (
        f"- {found.project}/{found.name} [{found.status}] id={found.id} "
        f"started {found.created_at:%Y-%m-%d %H:%M}{ended}" + (f": {shown}" if shown else "")
    )


type Goal = Literal["min", "max"]
MAX_COMPARED = 8
_LOWER_IS_BETTER = re.compile(
    r"(loss|err|error|wer|cer|perplexity|ppl|mse|mae|rmse|nll|distance|dist|latency|time|fid)"
    r"(?![a-z])",
    re.IGNORECASE,
)


def infer_goal(metric: str) -> Goal:
    """Whether a smaller or a larger value of this metric is better."""
    leaf = metric.rsplit("/", 1)[-1]
    return "min" if _LOWER_IS_BETTER.search(leaf) else "max"


def best_of(key: MetricKey, goal: Goal) -> tuple[float, int]:
    return (key.min_value, key.min_step) if goal == "min" else (key.max_value, key.max_step)


def _cell(text: object, limit: int = 40) -> str:
    """One table cell: experiment names and config come from the SDK, so keep them inert."""
    shown = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    shown = shown.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")
    return shown if len(shown) <= limit else shown[: limit - 1] + "…"


def _number(value: float) -> str:
    return f"{value:.6g}"


def _goal(args: Mapping[str, JsonValue], metric: str) -> Goal:
    goals = args.get("goals")
    given = goals.get(metric) if isinstance(goals, dict) else args.get("goal")
    return given if given in ("min", "max") else infer_goal(metric)  # type: ignore[return-value]


def _experiment_id(raw: object) -> UUID:
    try:
        return UUID(str(raw))
    except ValueError:
        raise ToolError("Unknown experiment id") from None


def _project(call: ToolContext, requested: object = None) -> str:
    # SDK projects are flat names. A project of the research workspace keeps its runs under its last
    # name, as the archive does. Any other nested path is not one: never guess from its suffix.
    owner = re.escape(f"user:{call.tenant.user_id}")
    scope = call.task.scope_id or call.bot.scope_id
    found = re.fullmatch(owner + r"(?:/domain:research)?/project:([^/]+)", scope)
    if found is None or not PROJECT.fullmatch(found[1]) or not call.readable(scope):
        raise ToolError("This chat belongs to no experiment project, so there is nothing to read")
    if requested not in (None, found[1]):
        raise ToolError(f"Only the project {found[1]} can be read here. Leave project out")
    return found[1]


def build_experiment_tools(experiments: ExperimentStore, *, analysis: bool = False) -> list[Tool]:
    async def listing(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        project = _project(call, args.get("project"))
        status = next((s for s in STATUSES if s == args.get("status")), None)
        limit = args.get("limit")
        page = await experiments.page(
            call.tenant,
            project=project,
            status=status,
            limit=limit if isinstance(limit, int) else 20,
        )
        if not page.items:
            return ToolResult("No experiments found.")
        return ToolResult("\n".join(_line(e) for e in page.items), trust="untrusted")

    async def detail(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        try:
            experiment_id = UUID(str(args["id"]))
        except ValueError:
            raise ToolError("Unknown experiment id") from None
        project = _project(call)
        found = await experiments.get(call.tenant, experiment_id)
        if found is None or found.project != project:
            raise ToolError("Unknown experiment id")
        try:
            keys = await experiments.keys(call.tenant, experiment_id)
            wanted = [k.key for k in keys][:8]
            series = await experiments.series(call.tenant, experiment_id, wanted, 12)
        except ExperimentNotFound:
            raise ToolError("Unknown experiment id") from None
        lines = [_line(found), f"config: {found.config}"]
        if found.notes:
            lines.append(f"notes: {found.notes[:1000]}")
        for key in keys[:40]:
            trend = series.get(key.key)
            shape = (
                " trend: " + ", ".join(f"{p.step}:{p.value:.4g}" for p in trend) if trend else ""
            )
            lines.append(
                f"{key.key}: {key.points} points, last step {key.last_step} = "
                f"{key.last_value:.6g}{shape}"
            )
        return ToolResult("\n".join(lines), trust="untrusted")

    async def load(call: ToolContext, raw: object) -> tuple[Experiment, dict[str, MetricKey]]:
        experiment_id = _experiment_id(raw)
        project = _project(call)
        found = await experiments.get(call.tenant, experiment_id)
        if found is None or found.project != project:
            raise ToolError("Unknown experiment id")
        try:
            keys = await experiments.keys(call.tenant, experiment_id)
        except ExperimentNotFound:
            raise ToolError("Unknown experiment id") from None
        return found, {k.key: k for k in keys}

    async def compare(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        raw_ids = args.get("ids")
        ids = list(dict.fromkeys(raw_ids)) if isinstance(raw_ids, list) else []
        if not 2 <= len(ids) <= MAX_COMPARED:
            raise ToolError(f"Compare 2 to {MAX_COMPARED} different experiments")
        loaded = [await load(call, raw) for raw in ids]
        wanted = args.get("metrics")
        if isinstance(wanted, list) and wanted:
            metrics = [str(m) for m in dict.fromkeys(wanted)][:8]
        else:
            common = set.intersection(*(set(keys) for _, keys in loaded))
            metrics = sorted(common or set().union(*(set(keys) for _, keys in loaded)))[:8]
        header = ["", *(f"{_cell(e.name, 30)} ({e.id})" for e, _ in loaded)]
        rows = [["status", *(e.status for e, _ in loaded)]]
        for metric in metrics:
            goal = _goal(args, metric)
            base = loaded[0][1].get(metric)
            best_row, last_row = [f"{_cell(metric)} best ({goal})"], [f"{_cell(metric)} last"]
            for _, keys in loaded:
                key = keys.get(metric)
                if key is None:
                    best_row.append("–")
                    last_row.append("–")
                    continue
                value, step = best_of(key, goal)
                delta = ""
                if base is not None and key is not base:
                    delta = f" ({value - best_of(base, goal)[0]:+.4g})"
                best_row.append(f"{_number(value)} @ {step}{delta}")
                last_row.append(f"{_number(key.last_value)} @ {key.last_step}")
            rows += [best_row, last_row]
        config_keys = sorted(set().union(*(set(e.config) for e, _ in loaded)))
        differing = [
            k
            for k in config_keys
            if len(
                {
                    json.dumps([k in e.config, e.config.get(k)], sort_keys=True, default=str)
                    for e, _ in loaded
                }
            )
            > 1
        ][:20]
        for name in differing:
            rows.append(
                [f"config.{_cell(name)}", *(_cell(e.config.get(name, "–")) for e, _ in loaded)]
            )
        lines = [
            "Deltas are against the first experiment. Best is over every logged point.",
            "| " + " | ".join(header) + " |",
            "|" + " --- |" * len(header),
            *("| " + " | ".join(row) + " |" for row in rows),
        ]
        if not metrics:
            lines.append("No metrics have been logged for these experiments.")
        return ToolResult("\n".join(lines), trust="untrusted")

    async def best(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        metric = str(args["metric"])
        goal = _goal(args, metric)
        project = _project(call, args.get("project"))
        status = next((s for s in STATUSES if s == args.get("status")), None)
        limit = args.get("limit")
        shown = limit if isinstance(limit, int) else 5
        scanned: list[tuple[float, int, Experiment, MetricKey]] = []
        seen, matched, cursor = 0, 0, None
        while True:
            page = await experiments.page(
                call.tenant,
                project=project,
                status=status,
                limit=100,
                cursor=cursor,
            )
            stats = await experiments.metric_stats(
                call.tenant, [item.id for item in page.items], metric
            )
            for found in page.items:
                key = stats.get(found.id)
                if key is not None:
                    value, step = best_of(key, goal)
                    scanned.append((value, step, found, key))
            matched += len(stats)
            # Keep only the best requested rows between pages, even on large projects.
            scanned.sort(
                key=lambda item: (item[0] if goal == "min" else -item[0], item[2].created_at)
            )
            del scanned[shown:]
            seen += len(page.items)
            cursor = page.next_cursor
            if cursor is None:
                break
        if not scanned:
            return ToolResult(f"No experiment among the {seen} checked has logged {metric}.")
        lines = [
            f"Top experiments by {_cell(metric)} ({goal}), best over every logged point; "
            f"{matched} of {seen} checked have this metric.",
            "| rank | experiment | status | best | last | id |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for rank, (value, step, found, key) in enumerate(scanned, 1):
            lines.append(
                f"| {rank} | {_cell(found.project)}/{_cell(found.name)} | {found.status} | "
                f"{_number(value)} @ {step} | {_number(key.last_value)} @ {key.last_step} | "
                f"{found.id} |"
            )
        return ToolResult("\n".join(lines), trust="untrusted")

    async def curve(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        found, keys = await load(call, args.get("id"))
        metric = str(args["metric"])
        key = keys.get(metric)
        if key is None:
            known = ", ".join(sorted(keys)[:20]) or "none"
            raise ToolError(f"This experiment has no metric {metric[:128]}; it has: {known}")
        points = args.get("points")
        wanted = points if isinstance(points, int) else 50
        try:
            series = (await experiments.series(call.tenant, found.id, [metric], wanted)).get(
                metric, []
            )
        except ExperimentNotFound:
            raise ToolError("Unknown experiment id") from None
        lines = [
            f"{_cell(found.project)}/{_cell(found.name)} ({found.id}) [{found.status}] {_cell(metric)}: "
            f"{key.points} points; min {_number(key.min_value)} @ {key.min_step}, "
            f"max {_number(key.max_value)} @ {key.max_step}, "
            f"last {_number(key.last_value)} @ {key.last_step}. Sampled steps:",
            ", ".join(f"{p.step}:{_number(p.value)}" for p in series),
        ]
        return ToolResult("\n".join(lines), trust="untrusted")

    goal_schema: dict[str, JsonValue] = {"type": "string", "enum": ["min", "max"]}
    metric_schema: dict[str, JsonValue] = {"type": "string", "minLength": 1, "maxLength": 128}
    id_schema: dict[str, JsonValue] = {"type": "string", "minLength": 36, "maxLength": 36}
    analysis_tools = [
        Tool(
            "experiments.compare",
            "Compare 2 to 8 experiments side by side: best and last value of each metric with "
            "deltas against the first one, and the config values that differ. Goals are "
            "inferred from metric names (loss, error: lower is better) unless given.",
            {
                "type": "object",
                "properties": {
                    "ids": {
                        "type": "array",
                        "items": id_schema,
                        "minItems": 2,
                        "maxItems": MAX_COMPARED,
                    },
                    "metrics": {"type": "array", "items": metric_schema, "maxItems": 8},
                    "goals": {
                        "type": "object",
                        "additionalProperties": goal_schema,
                        "maxProperties": 8,
                    },
                },
                "required": ["ids"],
                "additionalProperties": False,
            },
            "read",
            compare,
        ),
        Tool(
            "experiments.best",
            "Rank the user's experiments by one metric (best value over every logged point). "
            "Use it to answer which run was best.",
            {
                "type": "object",
                "properties": {
                    "metric": metric_schema,
                    "goal": goal_schema,
                    "project": {"type": "string", "maxLength": 100},
                    "status": {
                        "type": "string",
                        "enum": ["running", "finished", "failed", "crashed"],
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["metric"],
                "additionalProperties": False,
            },
            "read",
            best,
        ),
        Tool(
            "experiments.curve",
            "Show one metric of one experiment as sampled steps, with its min, max and last "
            "value, to judge convergence.",
            {
                "type": "object",
                "properties": {
                    "id": id_schema,
                    "metric": metric_schema,
                    "points": {"type": "integer", "minimum": 2, "maximum": 200},
                },
                "required": ["id", "metric"],
                "additionalProperties": False,
            },
            "read",
            curve,
        ),
    ]
    return (analysis_tools if analysis else []) + [
        Tool(
            "experiments.list",
            "List the user's ML experiments with their status and latest metrics.",
            {
                "type": "object",
                "properties": {
                    "project": {"type": "string", "maxLength": 100},
                    "status": {
                        "type": "string",
                        "enum": ["running", "finished", "failed", "crashed"],
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "additionalProperties": False,
            },
            "read",
            listing,
        ),
        Tool(
            "experiments.get",
            "Show one experiment: config, notes and the trend of each metric.",
            {
                "type": "object",
                "properties": {"id": {"type": "string", "minLength": 36, "maxLength": 36}},
                "required": ["id"],
                "additionalProperties": False,
            },
            "read",
            detail,
        ),
    ]
