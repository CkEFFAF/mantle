"""Bot tools that read the owner's experiments (focus F-03)."""

from collections.abc import Mapping
from uuid import UUID

from pydantic import JsonValue

from mantle.substrate.experiments_protocol import STATUSES, Experiment, ExperimentStore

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


def build_experiment_tools(experiments: ExperimentStore) -> list[Tool]:
    async def listing(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        project = args.get("project")
        status = next((s for s in STATUSES if s == args.get("status")), None)
        limit = args.get("limit")
        page = await experiments.page(
            call.tenant,
            project=project if isinstance(project, str) else None,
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
        found = await experiments.get(call.tenant, experiment_id)
        if found is None:
            raise ToolError("Unknown experiment id")
        keys = await experiments.keys(call.tenant, experiment_id)
        wanted = [k.key for k in keys][:8]
        series = await experiments.series(call.tenant, experiment_id, wanted, 12)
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

    return [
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
