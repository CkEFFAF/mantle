"""Route a single, server-validated MCP pause to the owning run attempt."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.tasks_protocol import Run

from .agent_connectors import AgentConnectors
from .long_results import LongResults
from .tools import ToolResult

type Key = tuple[UUID, UUID, int]


@dataclass(slots=True)
class Channel:
    updates: asyncio.Queue[Any]
    posted: bool = False
    busy: bool = False
    connectors: AgentConnectors | None = None
    denied: set[str] = field(default_factory=set)
    """Calls the owner turned down in this turn; asking again would only nag."""
    long: LongResults | None = None
    """Where the agent reads on in what was too long to show whole."""
    reminded: datetime | None = None
    """When the agent was last asked to report its progress."""


class AgentQuestions:
    def __init__(self) -> None:
        self._queues: dict[Key, Channel] = {}

    def open(
        self,
        ctx: TenantContext,
        run: Run,
        updates: asyncio.Queue[Any],
        long: LongResults | None = None,
    ) -> None:
        self._queues[ctx.user_id, run.id, run.lease_epoch] = Channel(updates, long=long)

    def close(self, ctx: TenantContext, run: Run, updates: asyncio.Queue[Any]) -> None:
        key = ctx.user_id, run.id, run.lease_epoch
        found = self._queues.get(key)
        if found and found.updates is updates:
            del self._queues[key]

    def active(self, ctx: TenantContext, run: Run) -> Channel | None:
        found = self._queues.get((ctx.user_id, run.id, run.lease_epoch))
        return found if found and not found.posted else None

    def post(self, ctx: TenantContext, run: Run, result: ToolResult) -> bool:
        found = self.active(ctx, run)
        if not found or not result.question:
            return False
        found.posted = True
        found.updates.put_nowait(result)
        return True
