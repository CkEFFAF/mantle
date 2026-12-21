"""Invocation-scoped MCP aliases. No external arguments or replies in ACP checkpoints."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from uuid import UUID

from mantle.core.protocol import Clock, JsonObject
from mantle.substrate.tasks_protocol import TaskStore

from .agent import ReadExternal
from .connector_permissions import CONNECTOR_PREFIX, AgentConnectorCatalog, NativeConnector
from .tools import ToolContext, ToolError, ToolResult

WIRE_PREFIX = "mantle.connector.t"
UNAVAILABLE = "External tool unavailable or outcome unknown. Do not retry automatically."


@dataclass(slots=True)
class AgentConnectors:
    context: ToolContext
    entries: dict[str, NativeConnector]
    tasks: TaskStore
    clock: Clock
    isolate: ReadExternal
    refresh: AgentConnectorCatalog
    device: UUID
    in_flight: bool = False

    @classmethod
    async def open(
        cls,
        call: ToolContext,
        device: UUID,
        catalog: AgentConnectorCatalog,
        tasks: TaskStore,
        clock: Clock,
        isolate: ReadExternal,
        check: Callable[[], Awaitable[None]],
    ) -> "AgentConnectors":
        context = replace(call, check_run=check)
        await check()
        tools = await catalog(context, device)
        entries = {
            WIRE_PREFIX + tool.definition.name.removeprefix(CONNECTOR_PREFIX): tool
            for tool in tools
        }
        if len(entries) != len(tools):
            raise ToolError(UNAVAILABLE)
        return cls(context, entries, tasks, clock, isolate, catalog, device)

    async def catalog(self) -> list[JsonObject]:
        if not self.entries or self.in_flight or not self.context.check_run:
            return []
        # Poll by connector, not by tool. This also prevents newly granted
        # aliases from entering a session that was launched with less access.
        live = {item.definition.name for item in await self.refresh(self.context, self.device)}
        found: list[JsonObject] = []
        for name, entry in self.entries.items():
            if entry.definition.name not in live:
                continue
            definition = entry.definition
            found.append(
                {
                    "name": name,
                    "description": definition.description,
                    "inputSchema": definition.parameters,
                }
            )
        await self.context.check_run()
        return found

    async def execute(
        self, name: str, args: JsonObject, approval: UUID | None = None
    ) -> ToolResult:
        call = self.context
        entry = self.entries.get(name)
        if not entry or self.in_flight or not call.check_run:
            raise ToolError(UNAVAILABLE)
        self.in_flight = True
        await call.check_run()
        # On cancellation, an unknown outcome or a lost channel, leave the durable
        # guard in place. A retry must stop before starting another agent.
        mark = {**call.run.checkpoint, "in_flight_tool": entry.definition.name}
        await self.tasks.checkpoint(
            call.tenant, call.run.id, mark, None, fence=(call.run, self.clock.now())
        )
        result = await entry.invoke(call, args, approval)
        if result.approval_id and approval is None and result.question:
            # ExternalRuntime atomically replaces the guard with the pending alias
            # and the approval ID after it stops the agent.
            return replace(result, pending_connector=name)
        if not result.ok or result.trust != "untrusted" or not result.references:
            raise ToolError(UNAVAILABLE)
        await entry.verify()
        await call.check_run()
        facts = await self.isolate(
            call.tenant,
            result.content,
            result.isolation_sources(),
            "Extract facts relevant to the requested tool operation.",
        )
        await entry.verify()
        await call.check_run()
        if approval is None:
            await self.tasks.checkpoint(
                call.tenant,
                call.run.id,
                call.run.checkpoint,
                None,
                fence=(call.run, self.clock.now()),
                tainted_by=result.references,
            )
            self.in_flight = False
        # On approval recovery ExternalRuntime writes a fixed receipt and the
        # provenance together, before attempting a new agent launch.
        return replace(result, content=facts)
