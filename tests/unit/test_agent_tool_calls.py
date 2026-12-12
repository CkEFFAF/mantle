"""Local coding agents call Mantle tools only during their own running operation."""

from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent_tools import AGENT_TOOLS, AgentToolCalls
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolRegistry, ToolResult
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

ALICE = TenantContext(UUID(int=5101))
BOB = TenantContext(UUID(int=5102))
BOT = UUID(int=5110)
LAPTOP = UUID(int=5120)
START = datetime(2026, 12, 11, 12, tzinfo=UTC)


def _tool(name: str, seen: list[ToolContext], *, fail: bool = False) -> Tool:
    async def handler(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        seen.append(call)
        if fail:
            raise ToolError("The bot cannot write to that scope")
        return ToolResult(f"{name}:{args.get('query', '')}")

    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": 20}},
        "additionalProperties": False,
    }
    return Tool(name, f"The {name} tool", schema, "read", handler)


async def _world() -> tuple[AgentToolCalls, list[ToolContext], UUID, InMemoryTaskStore]:
    clock = FakeClock(START)
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    await bots.create(ALICE, BotDraft(BOT, "coder", "Coder", "#4f46e5", sample_template()), START)
    runtime: dict[str, JsonValue] = {
        "kind": "acp",
        "device_id": str(LAPTOP),
        "agent": "claude",
        "cwd": "/home/me/project",
    }
    await bots.update(ALICE, BOT, BotChanges(runtime=runtime), None, START)
    tasks = InMemoryTaskStore(events, lambda ctx, bot: (3, "active") if bot == BOT else None)
    counter = iter(range(1, 999))
    service = TaskService(
        tasks, clock, lambda: UUID(int=0x0190_0000_0000_7000_8000_0000_0000_0000 + next(counter))
    )
    task = await service.create(
        ALICE, TaskDraft(UUID(int=5130), BOT, "Fix the test", {"kind": "user", "id": "u"})
    )
    (run,) = await tasks.runs(ALICE, task.id)
    seen: list[ToolContext] = []
    registry = ToolRegistry(
        [
            _tool("memory.recall", seen),
            _tool("memory.remember", seen, fail=True),
            _tool("device.run", seen),
        ]
    )
    return AgentToolCalls(registry, tasks, bots), seen, run.id, tasks


async def test_a_running_agent_session_calls_tools_as_untrusted() -> None:
    calls, seen, run_id, _ = await _world()
    found = await calls.call(ALICE, LAPTOP, run_id, "memory.recall", {"query": "split"})
    assert (found.ok, found.content) == (True, "memory.recall:split")
    (context,) = seen
    assert context.trust == "untrusted" and context.run.id == run_id

    catalog = await calls.call(ALICE, LAPTOP, run_id, "mantle.tools", {})
    assert [tool["name"] for tool in calls.catalog()] == ["memory.recall", "memory.remember"]
    assert '"memory.recall"' in catalog.content and "device.run" not in catalog.content
    assert set(AGENT_TOOLS) >= {"memory.recall", "memory.remember"}

    refused = await calls.call(ALICE, LAPTOP, run_id, "memory.remember", {})
    assert (refused.ok, refused.error) == (False, "The bot cannot write to that scope")
    invalid = await calls.call(ALICE, LAPTOP, run_id, "memory.recall", {"query": "x" * 50})
    assert not invalid.ok and invalid.error is not None and "too long" in invalid.error


async def test_calls_outside_the_agent_run_are_refused() -> None:
    calls, seen, run_id, tasks = await _world()
    other_device = await calls.call(ALICE, UUID(int=1), run_id, "memory.recall", {})
    stranger = await calls.call(BOB, LAPTOP, run_id, "memory.recall", {})
    unknown_run = await calls.call(ALICE, LAPTOP, UUID(int=2), "memory.recall", {})
    not_for_agents = await calls.call(ALICE, LAPTOP, run_id, "device.run", {})
    assert not any(o.ok for o in (other_device, stranger, unknown_run, not_for_agents))
    assert not_for_agents.error == "This tool is not available to agents"
    assert seen == []
