"""How long the tools of a run took, kept in its checkpoint (0011 §4.8).

Only names, counts and times: never arguments or output. A run's time goes to the model or to its
tools, and this says to which tools.
"""

from datetime import datetime

from pydantic import JsonValue

from mantle.core.protocol import JsonObject

TOOL_TIMES = "tool_times"
SLOWEST = 10


class ToolTimes:
    def __init__(self, saved: JsonValue = None) -> None:
        """``saved`` is what an earlier part of the same run left in the checkpoint."""
        old = saved if isinstance(saved, dict) else {}
        tools, slowest = old.get("tools"), old.get("slowest")
        self._tools: dict[str, list[int]] = {
            name: [n for n in row if isinstance(n, int)]
            for name, row in (tools.items() if isinstance(tools, dict) else ())
            if isinstance(row, list) and len(row) == 2
        }
        self._slowest: list[JsonObject] = [
            dict(row)
            for row in (slowest if isinstance(slowest, list) else ())
            if isinstance(row, dict) and isinstance(row.get("ms"), int)
        ]

    def add(self, tool: str, started: datetime, ended: datetime) -> None:
        took = max(0, round((ended - started).total_seconds() * 1000))
        count, total = self._tools.get(tool, [0, 0])
        self._tools[tool] = [count + 1, total + took]
        row: JsonObject = {"tool": tool, "at": started.isoformat(), "ms": took}
        self._slowest = sorted([*self._slowest, row], key=_took, reverse=True)[:SLOWEST]

    def saved(self) -> JsonObject:
        return {
            "tools": {name: [*row] for name, row in self._tools.items()},
            "slowest": [dict(row) for row in self._slowest],
        }


def _took(row: JsonObject) -> int:
    took = row["ms"]
    return took if isinstance(took, int) else 0
