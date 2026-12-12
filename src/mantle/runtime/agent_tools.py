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
from dataclasses import dataclass, replace
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, external_text
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.tasks_protocol import TaskStore, owns_run_lease

from .supervisor import RunTransaction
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
    def __init__(
        self,
        registry: ToolRegistry,
        tasks: TaskStore,
        bots: BotStore,
        clock: Clock,
        transaction: RunTransaction,
    ) -> None:
        self._registry = registry
        self._tasks = tasks
        self._bots = bots
        self._clock = clock
        self._transaction = transaction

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
        epoch: int,
        name: str,
        args: Mapping[str, JsonValue],
    ) -> CallOutcome:
        run = await self._tasks.get_run(ctx, run_id)
        if run is None or run.lease_epoch != epoch or run.status != "running":
            return refused("The operation is no longer running")
        bot = await self._bots.get(ctx, run.bot_id)
        task = await self._tasks.get(ctx, run.task_id)
        if (
            bot is None
            or bot.status != "active"
            or task is None
            or task.bot_id != bot.id
            or not owns_run_lease(run, run, self._clock.now())
            or bot.runtime.get("kind") != "acp"
            or str(bot.runtime.get("device_id")) != str(device_id)
        ):
            return refused("The operation is no longer running")
        if name == "mantle.tools":
            return CallOutcome(True, _json(self.catalog()))
        tool = self._registry.get(name) if name in AGENT_TOOLS else None
        if tool is None:
            return refused("This tool is not available to agents")
        if problem := check_arguments(tool.parameters, dict(args)):
            return refused(problem)
        context = ToolContext(ctx, bot, task, run, trust="untrusted")
        try:
            async with asyncio.timeout(tool.timeout_s):
                if name == "memory.remember":
                    async with self._transaction(ctx) as work:
                        locked = await self._bots.get(ctx, bot.id, work=work)
                        if locked is None or locked.version != bot.version:
                            raise ToolError("The bot permissions have changed")
                        if not await self._tasks.check_lease(
                            ctx, run, self._clock.now(), work=work
                        ):
                            raise ToolError("The operation is no longer running")
                        result = await tool.handler(replace(context, work=work), args)
                        # The lease can expire while the write is waiting for other locks.
                        if not await self._tasks.check_lease(
                            ctx, run, self._clock.now(), work=work
                        ):
                            raise ToolError("The operation is no longer running")
                else:
                    result = await tool.handler(context, args)
        except ToolError as error:
            return refused(str(error)[:4096] or "The tool failed")
        except TimeoutError:
            return refused("The tool timed out")
        latest = await self._bots.get(ctx, bot.id)
        if latest is None or latest.version != bot.version:
            return refused("The bot permissions have changed")
        current = await self._tasks.get_run(ctx, run_id)
        if not owns_run_lease(current, run, self._clock.now()):
            return refused("The operation is no longer running")
        if result.question is not None:
            return refused("This tool needs the owner; ask in the chat instead")
        return (
            CallOutcome(True, _render(result.content, result.trust, name))
            if result.ok
            else refused(result.content[:4096] or "The tool failed")
        )


def _render(text: str, trust: TrustLevel, tool: str) -> str:
    """Bound UTF-8 text before escaping so the external delimiter always closes."""
    source = f"tool:{tool}"
    overhead = len(external_text("", trust, source).encode())
    available = MAX_CONTENT - overhead
    raw = text[:MAX_CONTENT].encode()[:available].decode(errors="ignore")
    rendered = external_text(raw, trust, source)
    if len(rendered.encode()) > MAX_CONTENT:
        # Escaping &, < and > expands each input byte by at most five.
        raw = raw.encode()[: available // 5].decode(errors="ignore")
        rendered = external_text(raw, trust, source)
    return rendered


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)
