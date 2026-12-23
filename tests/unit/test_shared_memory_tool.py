"""A suggestion is bound to a live native run, never a model-chosen recipient."""

import json
from dataclasses import replace
from datetime import datetime
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.gateway.shared_memory import proposal_tool
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.shared_memory import shared_memory_tool
from mantle.runtime.shared_memory_policy import PROPOSE_SHARED
from mantle.runtime.tools import ToolContext, ToolError, ToolRegistry, check_arguments
from mantle.substrate.groups_protocol import Membership
from mantle.substrate.memory_spaces_protocol import SpaceRules, Submission
from tests.unit.test_research_tools import NOW, USER, _world

GROUP = UUID(int=8200)
PROJECT = f"group:{GROUP}/project:lab"
CONTEXT = TenantContext(USER.user_id, (GROUP,), (GROUP,))
ARGS: JsonObject = {"kind": "fact", "text": "The lab uses dataset v2."}


async def _call() -> ToolContext:
    raw = (await _world()).ctx
    return replace(
        raw,
        tenant=CONTEXT,
        bot=replace(
            raw.bot, tools=[PROPOSE_SHARED], projects=[PROJECT], runtime={"kind": "native"}
        ),
        task=replace(raw.task, scope_id=PROJECT + "/task:experiment", status="running"),
        run=replace(raw.run, status="running"),
        permission_checked=True,
    )


async def test_only_offer_to_current_group_project_and_recheck_at_invocation() -> None:
    call = await _call()
    submit = AsyncMock()
    tool = shared_memory_tool(submit)
    registry = ToolRegistry([tool])
    assert tool.name == PROPOSE_SHARED and tool.action_class == "memory.write"
    assert registry.for_bot(call.bot, context=call, permissions=True) == [tool]
    assert not registry.for_bot(call.bot, context=call)
    assert not registry.for_bot(call.bot, permissions=True)
    assert (await tool.handler(await tool.prepare(call, ARGS), ARGS)).ok
    submit.assert_awaited_once_with(call, GROUP, "fact", ARGS["text"])
    with pytest.raises(ToolError):
        await tool.handler(replace(call, permission_checked=False), ARGS)
    for denied in (
        replace(call, trust="untrusted"),
        replace(call, tainted_by=("old-input",)),
        replace(call, tenant=TenantContext(USER.user_id, (GROUP,))),
        replace(call, tenant=TenantContext(UUID(int=888))),
        replace(call, bot=replace(call.bot, status="paused")),
        replace(call, bot=replace(call.bot, runtime={"kind": "acp"})),
        replace(call, bot=replace(call.bot, projects=[])),
        replace(call, bot=replace(call.bot, tools=[])),
        replace(call, task=replace(call.task, scope_id=PROJECT + "-other")),
        replace(call, task=replace(call.task, scope_id=PROJECT + "/project:other")),
        replace(
            call, task=replace(call.task, created_by={"source": "handoff", "trust": "untrusted"})
        ),
        replace(call, task=replace(call.task, status="done")),
        replace(call, run=replace(call.run, ended_at=NOW)),
        replace(call, run=replace(call.run, tainted_by=("old-input",))),
        replace(call, run=replace(call.run, task_id=UUID(int=123))),
        replace(call, run=replace(call.run, bot_id=UUID(int=124))),
    ):
        assert not registry.for_bot(denied.bot, context=denied, permissions=True)
        with pytest.raises(ToolError):
            await tool.prepare(denied, ARGS)
        with pytest.raises(ToolError):
            await tool.handler(denied, ARGS)
    for key, value in (
        ("group_id", str(GROUP)),
        ("bot_id", str(call.bot.id)),
        ("source_memory_id", str(GROUP)),
        ("kind", "knowledge"),
        ("text", "x" * 501),
    ):
        args: JsonObject = {**ARGS, key: value}
        assert check_arguments(tool.parameters, args)
        with pytest.raises(ToolError):
            await tool.handler(call, args)
    assert submit.await_count == 1


@pytest.mark.parametrize("engine", [False, True])
async def test_native_dispatch_enforces_permission_and_redacts_proposal(engine: bool) -> None:
    world = await _world({"class": "memory.write", "decision": "allow"})
    call = await _call()
    bot = replace(call.bot, permission_mode=world.ctx.bot.permission_mode)
    submit = AsyncMock()
    model = ScriptedModel(
        [
            ModelReply("", (CallRef("first", PROPOSE_SHARED, json.dumps(ARGS)),), "sim"),
            ModelReply("done", (), "sim"),
        ]
    )
    runtime = AgentRuntime(
        permissions=world.guard if engine else None,
        model=model,
        tasks=world.tasks,
        service=world.service,
        registry=ToolRegistry([shared_memory_tool(submit)]),
        clock=FakeClock(NOW),
    )
    events = [event async for event in runtime.execute(RunHandle(USER, bot, call.task, call.run))]
    assert [t.name for t in model.calls[0].tools] == ([PROPOSE_SHARED] if engine else [])
    assert str(ARGS["text"]) not in repr(events)
    assert submit.await_count == int(engine)
    if engine:
        assert submit.await_args is not None
        actual, group, kind, text = submit.await_args.args
        assert actual.permission_checked and actual.trust == "internal"
        assert (group, kind, text) == (GROUP, "fact", ARGS["text"])


async def test_direct_remember_never_bypasses_proposals_even_after_approval() -> None:
    call = await _call()
    memory = AsyncMock()
    tools = build_core_tools(
        memory=memory, records=Mock(), refs=Mock(), tasks=Mock(), clock=FakeClock(NOW), ids=Mock()
    )
    tool = next(t for t in tools if t.name == "memory.remember")
    assert call.permission_checked and call.writable(PROJECT)
    for project in (PROJECT, PROJECT + "/task:experiment"):
        args: JsonObject = {"project": project, "kind": "fact", "content": "lab result"}
        with pytest.raises(ToolError, match="cannot write"):
            await tool.prepare(call, args)
        with pytest.raises(ToolError, match="cannot write"):
            await tool.handler(call, args)
    memory.remember.assert_not_awaited()


async def test_gateway_rechecks_roles_bot_lease_and_task_inside_submission() -> None:
    call = replace(await _call(), tenant=USER)
    groups, bots, tasks, store = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    groups.memberships.return_value = [
        Membership(GROUP, "editor"),
        Membership(UUID(int=777), "owner"),
    ]
    bots.get.return_value = call.bot
    tasks.check_lease.return_value = True
    tasks.get.return_value = call.task
    store.rules.return_value = SpaceRules(submit="direct")
    unit = Mock()
    saved: list[Submission] = []
    tool = proposal_tool(Mock(), FakeClock(NOW), Mock(), groups, Mock(), bots, tasks)
    with patch(
        "mantle.gateway.shared_memory.PostgresMemorySpaceStore", return_value=store
    ) as make_store:

        async def persist(ctx: TenantContext, row: Submission, when: datetime) -> None:
            assert ctx == CONTEXT and when == NOW
            await make_store.call_args.kwargs["verify_bot"](unit)
            saved.append(row)

        store.submit.side_effect = persist
        assert (await tool.handler(call, ARGS)).ok
        assert len(saved) == 1 and saved[0].bot_id == call.bot.id
        assert saved[0].group_id == GROUP and saved[0].source_memory_id is None
        bots.get.assert_awaited_once_with(CONTEXT, call.bot.id, work=unit)
        tasks.check_lease.assert_awaited_once_with(CONTEXT, call.run, NOW, work=unit)
        tasks.get.assert_awaited_once_with(CONTEXT, call.task.id, work=unit, lock=True)
        for method, changed in (
            (groups.memberships, []),
            (groups.memberships, [Membership(GROUP, "viewer")]),
            (bots.get, replace(call.bot, tools=[])),
            (tasks.check_lease, False),
            (tasks.get, replace(call.task, scope_id=PROJECT + "-other")),
            (tasks.get, replace(call.task, status="cancelled")),
            (tasks.get, replace(call.task, created_by={"source": "handoff", "trust": "untrusted"})),
        ):
            previous = method.return_value
            method.return_value = changed
            with pytest.raises(ToolError, match="proposal unavailable"):
                await tool.handler(call, ARGS)
            method.return_value = previous
        assert len(saved) == 1
