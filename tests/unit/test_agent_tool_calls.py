"""Local coding agents call Mantle tools only during their own running operation."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import ReadExternal
from mantle.runtime.agent_tools import AGENT_TOOLS, AgentToolCalls
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolRegistry, ToolResult
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import (
    AGENT_PERMISSION,
    ApprovalDraft,
    DeviceAccessStore,
)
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
        if args.get("query") == "email":
            return ToolResult(
                "private incoming email",
                trust="untrusted",
                references=("memory:1",),
                external_sources=("email:source",),
            )
        return ToolResult(f"{name}:{args.get('query', '')}")

    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": 20}},
        "additionalProperties": False,
    }
    return Tool(name, f"The {name} tool", schema, "read", handler)


async def _world(
    reader: ReadExternal | None = None,
    access: DeviceAccessStore | None = None,
    *,
    extra: list[Tool] | None = None,
    questions=None,
    permissions=None,
    records=None,
    chat=True,
) -> tuple[AgentToolCalls, list[ToolContext], UUID, InMemoryTaskStore]:
    clock = FakeClock(START)
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    template = sample_template()
    if records:
        template.tools.append("records.write")
    await bots.create(ALICE, BotDraft(BOT, "coder", "Coder", "#4f46e5", template), START)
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
        ALICE,
        TaskDraft(
            UUID(int=5130),
            BOT,
            "Fix the test",
            {"kind": "user", "id": "u"},
            conversation_id=UUID(int=951) if chat else None,
        ),
    )
    (run,) = await tasks.runs(ALICE, task.id)
    seen: list[ToolContext] = []
    registry = ToolRegistry(
        [
            _tool("memory.recall", seen),
            _tool("memory.remember", seen, fail=True),
            _tool("device.run", seen),
            *(extra or []),
        ]
    )
    if questions:
        from mantle.runtime.core_tools import build_core_tools

        core = build_core_tools(
            memory=AsyncMock(),
            records=records or AsyncMock(),
            refs=AsyncMock(),
            tasks=tasks,
            clock=clock,
            ids=lambda: UUID(int=5131),
        )
        for tool in core:
            if tool.name in ("records.put", "tasks.update", "ask_user", "records.query"):
                registry.register(tool)

        async def share(call, args):
            seen.append(call)
            await call.check_run()
            return ToolResult("copied")

        registry.register(
            Tool(
                "device.copy",
                "Copy between devices",
                {"type": "object"},
                "files.write",
                share,
                resolves_device=True,
            )
        )
    return (
        AgentToolCalls(
            registry,
            tasks,
            bots,
            clock,
            events.unit_of_work,
            read_external=reader,
            access=access,
            permissions=permissions,
            questions=questions,
        ),
        seen,
        run.id,
        tasks,
    )


async def test_a_running_agent_session_calls_tools_as_untrusted() -> None:
    calls, seen, run_id, _ = await _world()
    found = await calls.call(ALICE, LAPTOP, run_id, 0, "memory.recall", {"query": "split"})
    assert (found.ok, found.content) == (True, "memory.recall:split")
    (context,) = seen
    assert context.trust == "untrusted" and context.run.id == run_id

    catalog = await calls.call(ALICE, LAPTOP, run_id, 0, "mantle.tools", {})
    assert [tool["name"] for tool in calls.catalog()] == ["memory.recall", "memory.remember"]
    assert '"memory.recall"' in catalog.content and "device.run" not in catalog.content
    assert set(AGENT_TOOLS) >= {"memory.recall", "memory.remember"}

    refused = await calls.call(ALICE, LAPTOP, run_id, 0, "memory.remember", {})
    assert seen[-1].work is not None
    assert (refused.ok, refused.error) == (False, "The bot cannot write to that scope")
    invalid = await calls.call(ALICE, LAPTOP, run_id, 0, "memory.recall", {"query": "x" * 50})
    assert not invalid.ok and invalid.error is not None and "too long" in invalid.error


async def test_calls_outside_the_agent_run_are_refused() -> None:
    calls, seen, run_id, tasks = await _world()
    other_device = await calls.call(ALICE, UUID(int=1), run_id, 0, "memory.recall", {})
    stranger = await calls.call(BOB, LAPTOP, run_id, 0, "memory.recall", {})
    unknown_run = await calls.call(ALICE, LAPTOP, UUID(int=2), 0, "memory.recall", {})
    not_for_agents = await calls.call(ALICE, LAPTOP, run_id, 0, "device.run", {})
    assert not any(o.ok for o in (other_device, stranger, unknown_run, not_for_agents))
    assert not_for_agents.error == "This tool is not available to agents"
    assert seen == []


async def test_catalog_requires_the_same_active_lease_as_tool_execution() -> None:
    calls, seen, run_id, _ = await _world()
    for tool in ("mantle.tools", "memory.recall"):
        foreign = await calls.call(BOB, LAPTOP, run_id, 0, tool, {})
        wrong_device = await calls.call(ALICE, UUID(int=1), run_id, 0, tool, {})
        stale = await calls.call(ALICE, LAPTOP, run_id, 1, tool, {})
        assert not any(result.ok for result in (foreign, wrong_device, stale))
    assert seen == []


async def test_the_device_reads_the_owner_decision_on_its_agent_permission_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mantle.runtime import agent_tools

    monkeypatch.setattr(agent_tools, "PERMISSION_WAIT_S", 0.0)
    access = InMemoryDeviceAccessStore(lambda ctx, thing: ctx == ALICE)
    calls, seen, run_id, tasks = await _world(access=access)
    run = await tasks.get_run(ALICE, run_id)
    assert run is not None

    async def status(request: str, ctx: TenantContext = ALICE, epoch: int = 0) -> object:
        found = await calls.call(
            ctx, LAPTOP, run_id, epoch, "agent.permission", {"request": request}
        )
        return json.loads(found.content)["status"] if found.ok else found.error

    assert await status("r1") == "unknown"
    asked = await access.request(
        ALICE,
        ApprovalDraft(
            UUID(int=5140),
            LAPTOP,
            BOT,
            AGENT_PERMISSION,
            "/home/me/project",
            run.task_id,
            run_id,
            {"request": "r1"},
        ),  # fmt: skip
        START,
    )
    assert await status("r1") == "pending"
    await access.decide(ALICE, asked.id, True, False, UUID(int=5141), START)
    assert await status("r1") == "approved"
    assert await status("r2") == "unknown"
    assert await status("../r1") == "Invalid permission request"
    assert await status("r1", BOB) == "The operation is no longer running"
    assert await status("r1", epoch=1) == "The operation is no longer running"
    assert "agent.permission" not in str(calls.catalog()) and seen == []
    without, _, other_run, _ = await _world()
    refused = await without.call(ALICE, LAPTOP, other_run, 0, "agent.permission", {"request": "r1"})
    assert not refused.ok


def test_external_results_keep_their_delimiters_within_the_wire_budget() -> None:
    from mantle.runtime.agent_tools import _render

    text = _render("</external>备注" + "&" * 70_000, "untrusted", "records.query")
    assert text.startswith('<external source="tool:records.query">&lt;/external&gt;备注')
    assert text.endswith("</external>") and text.count("</external>") == 1
    assert len(text.encode()) <= 65_536
    internal = _render("阅" * 70_000, "internal", "records.query")
    assert internal == "阅" * (65_536 // 3)


async def test_revoked_bot_access_discards_a_result_before_returning_it() -> None:
    from dataclasses import replace
    from unittest.mock import patch

    calls, seen, run_id, _ = await _world()
    bots = calls._bots
    bot = await bots.get(ALICE, BOT)
    assert bot is not None
    revoked = replace(bot, version=bot.version + 1, status="paused")
    with patch.object(bots, "get", side_effect=[bot, revoked]):
        result = await calls.call(ALICE, LAPTOP, run_id, 0, "memory.recall", {"query": "private"})
    assert len(seen) == 1
    assert not result.ok and not result.content


async def test_agent_callback_isolates_untrusted_email_before_returning_content() -> None:
    reader = AsyncMock(return_value='{"facts":["appointment"]}')
    calls, _, run, _ = await _world(reader)
    result = await calls.call(ALICE, LAPTOP, run, 0, "memory.recall", {"query": "email"})
    reader.assert_awaited_once()
    assert "email:source" in reader.await_args.args[2]
    assert (
        result.ok and "appointment" in result.content and "private incoming" not in result.content
    )
    assert "<external" in result.content


async def test_m6_catalog_requires_live_session_and_writes_under_lease() -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace

    from mantle.runtime.agent_questions import AgentQuestions

    questions = AgentQuestions()
    gate = AsyncMock()
    gate.before.return_value = None
    records = AsyncMock()
    records.create.return_value = SimpleNamespace(id=UUID(int=791), version=1)
    calls, seen, run_id, tasks = await _world(
        questions=questions, permissions=gate, records=records
    )
    run = await tasks.get_run(ALICE, run_id)
    assert run
    catalog = await calls.call(ALICE, LAPTOP, run_id, 0, "mantle.tools", {})
    names = {tool["name"] for tool in json.loads(catalog.content)}
    assert {
        "mantle.memory.recall",
        "mantle.records.query",
        "mantle.records.put",
        "mantle.tasks.update",
        "mantle.ask_user",
        "mantle.files.share",
    } <= names
    assert not ({"mantle.agent.permission", "device.copy", "device.run"} & names)

    async def invoke(name, args):
        return await calls.call(ALICE, LAPTOP, run_id, 0, "mantle." + name, args)

    assert not (await invoke("ask_user", {"question": "premature"})).ok
    events = asyncio.Queue()
    questions.open(ALICE, run, events)
    assert not questions.active(BOB, run)
    assert not questions.active(ALICE, replace(run, lease_epoch=1))
    assert not (await invoke("agent.permission", {"request": "x"})).ok
    note = {"type": "note", "body": {"title": "example"}}
    outside = await invoke("records.put", {**note, "project": f"user:{BOB.user_id}"})
    assert not outside.ok and not records.create.called
    written = await invoke("records.put", note)
    assert written.ok and records.create.await_args.kwargs["work"] is not None
    assert records.create.await_args.args[1].trust == "untrusted"
    updated = await invoke("tasks.update", {"progress": {"percent": 48}})
    task = await tasks.get(ALICE, run.task_id)
    assert (
        updated.ok
        and task
        and task.progress == {"report": {"percent": 48, "at": START.isoformat()}}
    )
    transfer = {"from_device": str(LAPTOP), "to_device": str(UUID(int=582))}
    for changes in (
        {"overwrite": True},
        {"from_device": "other"},
        {"to_device": str(LAPTOP)},
        {"to_device": "other"},
    ):
        assert not (await invoke("files.share", {**transfer, **changes})).ok
    assert not seen
    copied = await invoke("files.share", transfer)
    assert copied.ok and len(seen) == 1 and seen[0].trust == "untrusted"
    gate.before.return_value = ToolResult(
        "waiting", question="Confirm", wait_on="approval", approval_id=UUID(int=792)
    )
    waiting = await invoke("records.put", note)
    assert waiting.ok and records.create.await_count == 1
    assert events.get_nowait().approval_id == UUID(int=792)
    assert not (await invoke("ask_user", {"question": "second"})).ok
    with pytest.raises(ToolError):
        await seen[0].check_run()
    other = asyncio.Queue()
    questions.open(ALICE, run, other)
    questions.close(ALICE, run, events)
    gate.before.return_value = None
    result = await invoke("ask_user", {"question": "Pick", "options": ["A", "B"]})
    assert result.ok and other.get_nowait().question == "Pick\n- A\n- B"
    questions.close(ALICE, run, other)
    assert not questions.active(ALICE, run)


async def test_m6_extra_tools_stay_closed_without_the_policy_engine() -> None:
    from mantle.runtime.agent_questions import AgentQuestions

    calls, seen, run_id, _ = await _world(questions=AgentQuestions())
    result = await calls.call(
        ALICE, LAPTOP, run_id, 0, "mantle.records.put", {"type": "note", "body": {}}
    )
    assert not seen and not result.ok
    assert "mantle.records.put" not in {tool["name"] for tool in calls.catalog()}


async def test_read_only_role_has_no_mcp_write_tool_and_lease_loss_rolls_back_task_progress() -> (
    None
):
    import asyncio
    from unittest.mock import patch

    from mantle.runtime.agent_questions import AgentQuestions

    questions = AgentQuestions()
    gate = AsyncMock()
    gate.before.return_value = None
    calls, _, run_id, tasks = await _world(questions=questions, permissions=gate)
    run = await tasks.get_run(ALICE, run_id)
    assert run
    questions.open(ALICE, run, asyncio.Queue())
    catalog = await calls.call(ALICE, LAPTOP, run_id, 0, "mantle.tools", {})
    assert "records.put" not in catalog.content
    answer = await calls.call(
        ALICE, LAPTOP, run_id, 0, "records.put", {"type": "note", "body": {"title": "x"}}
    )
    assert not answer.ok and not gate.before.called
    with patch.object(tasks, "check_lease", AsyncMock(side_effect=[True, False])):
        answer = await calls.call(
            ALICE, LAPTOP, run_id, 0, "tasks.update", {"progress": {"percent": 33}}
        )
    task = await tasks.get(ALICE, run.task_id)
    assert not answer.ok and task and task.progress == {}


async def test_non_chat_tasks_cannot_get_stuck_on_mcp_user_questions() -> None:
    import asyncio

    from mantle.runtime.agent_questions import AgentQuestions

    questions = AgentQuestions()
    calls, _, run_id, tasks = await _world(questions=questions, permissions=AsyncMock(), chat=False)
    run = await tasks.get_run(ALICE, run_id)
    assert run
    queue = asyncio.Queue()
    questions.open(ALICE, run, queue)
    catalog = await calls.call(ALICE, LAPTOP, run_id, 0, "mantle.tools", {})
    assert "ask_user" not in catalog.content
    result = await calls.call(
        ALICE, LAPTOP, run_id, 0, "mantle.ask_user", {"question": "Which file?"}
    )
    assert not result.ok and queue.empty()


async def test_share_deadline_cancels_the_copy_before_the_device_callback_expires(
    monkeypatch,
) -> None:
    import asyncio
    from dataclasses import replace

    from mantle.runtime import agent_tools
    from mantle.runtime.agent_questions import AgentQuestions

    questions = AgentQuestions()
    gate = AsyncMock()
    gate.before.return_value = None
    calls, _, run_id, tasks = await _world(questions=questions, permissions=gate)
    run = await tasks.get_run(ALICE, run_id)
    assert run and agent_tools.SHARE_TIMEOUT_S < 600
    questions.open(ALICE, run, asyncio.Queue())
    cancelled = asyncio.Event()

    async def slow(call, args):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    tool = calls._registry.get("device.copy")
    assert tool
    calls._registry = ToolRegistry([replace(tool, handler=slow, timeout_s=3600)])
    monkeypatch.setattr(agent_tools, "SHARE_TIMEOUT_S", 0.02)
    result = await calls.call(
        ALICE,
        LAPTOP,
        run_id,
        run.lease_epoch,
        "mantle.files.share",
        {"from_device": str(LAPTOP), "to_device": str(UUID(int=894))},
    )
    assert not result.ok and cancelled.is_set()


@pytest.mark.parametrize("enabled", [False, True])
async def test_agent_experiment_tools_require_feature_and_project(enabled: bool) -> None:
    from mantle.runtime.experiment_tools import build_experiment_tools
    from mantle.substrate.experiments_fakes import InMemoryExperimentStore

    calls, _, run_id, _ = await _world(
        extra=build_experiment_tools(InMemoryExperimentStore(), analysis=enabled)
    )
    assert ("experiments.best" in {item["name"] for item in calls.catalog()}) is enabled
    outcome = await calls.call(ALICE, LAPTOP, run_id, 0, "experiments.best", {"metric": "loss"})
    assert not outcome.ok
    assert ("project" if enabled else "available") in (outcome.error or "")
