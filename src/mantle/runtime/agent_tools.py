"""Mantle tools for local coding agents (M3-07).

A Claude, Codex or Gemini session run by a local agent bot (F-02) reaches these tools through
an MCP server the device client starts for that session. Calls travel over the device's
authenticated link as ``call`` frames tied to the running invoke, so the agent never holds a
credential. A call is served only while that run is running on that device for that bot, and
it runs with ``untrusted`` trust: what the agent asks to remember is stored as untrusted.
"""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.tasks_protocol import TaskStore

from .tools import ToolContext, ToolError, ToolRegistry, check_arguments

AGENT_TOOLS = (
    "memory.recall",
    "memory.remember",
    "records.query",
    "experiments.list",
    "experiments.get",
)
MAX_CONTENT = 65_536


@dataclass(frozen=True, slots=True)
class CallOutcome:
    ok: bool
    content: str = ""
    error: str | None = None


def refused(message: str) -> CallOutcome:
    return CallOutcome(False, error=message)


class AgentToolCalls:
    def __init__(self, registry: ToolRegistry, tasks: TaskStore, bots: BotStore) -> None:
        self._registry = registry
        self._tasks = tasks
        self._bots = bots

    def catalog(self) -> list[dict[str, JsonValue]]:
        """The tools an agent may call, as MCP tool definitions."""
        found: list[dict[str, JsonValue]] = []
        for name in AGENT_TOOLS:
            tool = self._registry.get(name)
            if tool is not None:
                found.append(
                    {"name": name, "description": tool.description, "inputSchema": tool.parameters}
                )
        return found

    async def call(
        self,
        ctx: TenantContext,
        device_id: UUID,
        run_id: UUID,
        name: str,
        args: Mapping[str, JsonValue],
    ) -> CallOutcome:
        if name == "mantle.tools":
            return CallOutcome(True, _json(self.catalog()))
        tool = self._registry.get(name) if name in AGENT_TOOLS else None
        if tool is None:
            return refused("This tool is not available to agents")
        run = await self._tasks.get_run(ctx, run_id)
        if run is None or run.status != "running":
            return refused("The operation is no longer running")
        bot = await self._bots.get(ctx, run.bot_id)
        task = await self._tasks.get(ctx, run.task_id)
        if (
            bot is None
            or task is None
            or bot.runtime.get("kind") != "acp"
            or str(bot.runtime.get("device_id")) != str(device_id)
        ):
            return refused("The operation is no longer running")
        if problem := check_arguments(tool.parameters, dict(args)):
            return refused(problem)
        context = ToolContext(ctx, bot, task, run, trust="untrusted")
        try:
            result = await asyncio.wait_for(tool.handler(context, args), tool.timeout_s)
        except ToolError as error:
            return refused(str(error)[:4096] or "The tool failed")
        except TimeoutError:
            return refused("The tool timed out")
        if result.question is not None:
            return refused("This tool needs the owner; ask in the chat instead")
        return (
            CallOutcome(result.ok, result.content[:MAX_CONTENT])
            if result.ok
            else refused(result.content[:4096] or "The tool failed")
        )


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)
