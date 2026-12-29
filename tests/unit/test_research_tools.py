"""Research tools can inspect the current project or propose, never execute (m32 §3.4)."""

import asyncio
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.permissions import RESEARCH_ACTIONS
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import AGENT_TOOLS, AgentToolCalls
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.research_policy import DOC_DRAFT, REVIEWED, WEEKLY_WRITE
from mantle.runtime.research_tools import (
    RESEARCH_READS,
    RESEARCH_WRITES,
    build_research_tools,
)
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

NOW = datetime(2026, 12, 18, tzinfo=UTC)
USER = TenantContext(UUID(int=1))
ROOT = f"user:{USER.user_id}"
PROJECT = f"{ROOT}/domain:research/project:hub"
BOT = UUID(int=2)
ID = str(UUID(int=11))
EXAMPLES: dict[str, JsonObject] = {
    "research.ideas": {},
    "research.idea": {"id": ID},
    "research.variant": {"id": ID},
    "research.search": {"q": "sketch"},
    "research.backlinks": {"id": ID},
    "research.codebase": {},
    "research.read": {"ref": "F-01"},
    "research.queue": {},
    "research.queue.plan": {"item_id": ID, "mode": "auto", "gpu_mem_gb": 6, "reason": "实测 5"},
    "research.weekly": {},
    "research.weekly.write": {"part": "paper", "content": {"say": "方法一节改写了"}},
    "bot.remind": {"after": 60, "note": "核对实验进度", "context_refs": [ID]},
    "research.idea.create": {"slug": "a-1", "title": "sample"},
    "research.idea.update": {"idea_id": ID, "version": 1, "origin": "## 现象\n尾部召回低"},
    "research.variant.update": {"variant_id": ID, "version": 1, "result_summary": "mR@50 24.1"},
    "research.variant.derive": {
        "idea_id": ID,
        "parent_id": ID,
        "slug": "a.2",
        "title": "sample",
        "change_summary": "new",
    },
    "research.finding.add": {
        "kind": "result",
        "title": "x",
        "body": "y",
        "evidence": [{"kind": "run", "id": ID}],
    },
    "research.finding.update": {
        "finding_id": ID,
        "version": 1,
        "status": "verified",
        "evidence": [{"kind": "variant", "id": ID}],
    },
    "research.claim.update": {"claim_id": ID, "version": 1, "status": "consistent", "note": "ok"},
    "research.queue.submit": {"variant_id": ID, "reason": "next"},
    "research.queue.reorder": {"revision": 0, "item_ids": [ID]},
    "research.run.stop": {"run_id": ID, "reason": "done"},
    "research.baseline.register": {
        "method": "equal",
        "source": "reported",
        "eval_set": "val",
        "metrics": {"recall": 0.4},
        "citation": "source",
    },
    "research.test_eval.request": {"variant_id": ID, "run_id": ID, "reason": "private evidence"},
    "research.board.design": {"board_id": ID, "version": 1, "definition": {"charts": []}},
    "research.snapshot.create": {"kind": "table", "spec": {"rows": [ID]}},
    "research.doc.draft": {
        "kind": "domain",
        "name": "3DSSG",
        "summary": "数据集划分",
        "text": "# 3DSSG\n训练集 $n=1061$",
    },
}


@dataclass
class World:
    ctx: ToolContext
    tools: dict[str, Tool]
    calls: list[tuple[str, str, str, JsonObject]]
    guard: ToolPermissions
    tasks: InMemoryTaskStore
    service: TaskService
    bots: InMemoryBotStore
    access: InMemoryDeviceAccessStore
    events: InMemoryEventLog

    def offered(self, call: ToolContext, *, permissions: bool = True) -> set[str]:
        registry = ToolRegistry(list(self.tools.values()))
        return {
            t.name
            for t in registry.for_bot(call.bot, context=call, now=NOW, permissions=permissions)
        }

    def context(self, name: str) -> ToolContext:
        return replace(self.ctx, invocation={"name": name, "arguments": json.dumps(EXAMPLES[name])})


async def _world(rule: JsonObject | None = None) -> World:
    clock = FakeClock(NOW)
    counter = iter(range(100, 500))

    def ids() -> UUID:
        return UUID(int=next(counter))

    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    template = replace(sample_template(), tools=list(EXAMPLES))
    await bots.create(USER, BotDraft(BOT, "helper", "Helper", "#4f46e5", template), NOW)
    policy: JsonObject = {"preset": "custom", "rules": [rule] if rule else []}
    bot = await bots.update(
        USER, BOT, BotChanges(projects=(PROJECT,), permission_mode=policy), None, NOW
    )
    access = InMemoryDeviceAccessStore(lambda ctx, key: ctx == USER and key == BOT, bots)
    guard = ToolPermissions(PermissionEngine(bots, events, clock), access, clock, ids, 60)
    tasks = InMemoryTaskStore(
        events, lambda ctx, key: (1, "active") if ctx == USER and key == BOT else None
    )
    service = TaskService(tasks, clock, ids)
    task = await service.create(
        USER, TaskDraft(ids(), BOT, "inspect", {}, scope_id=PROJECT + "/task:one")
    )
    (run,) = await tasks.runs(USER, task.id)
    calls: list[tuple[str, str, str, JsonObject]] = []

    async def read(call: ToolContext, name: str, scope: str, args: JsonObject) -> str:
        calls.append(("read", name, scope, args))
        return "archived text"

    async def propose(call: ToolContext, name: str, scope: str, args: JsonObject) -> str:
        calls.append(("draft", name, scope, args))
        return "pending confirmation"

    assert {t.name for t in build_research_tools(read)} == RESEARCH_READS
    tools = {t.name: t for t in build_research_tools(read, propose)}
    return World(
        ToolContext(USER, bot, task, run), tools, calls, guard, tasks, service, bots, access, events
    )


@pytest.mark.parametrize("name", EXAMPLES)
async def test_exact_project_candidate_or_read(name: str) -> None:
    world = await _world()
    ctx = world.context(name)
    assert set(world.tools) == set(EXAMPLES) == world.offered(ctx)
    tool = world.tools[name]
    assert not tool.resolves_device
    if name in RESEARCH_WRITES:
        # Only the plan of a waiting run (m32 Q-02) and the weekly report (0027) count at once.
        direct = ("research.queue.plan", "research.weekly.write")
        assert ("Draft only" in tool.description) == (name not in direct)
        assert tool.action_class == RESEARCH_ACTIONS[RESEARCH_WRITES[name]]
    else:
        assert tool.action_class == "read"
    result = await tool.handler(ctx, EXAMPLES[name])
    assert result.trust == "untrusted" and result.isolation_sources()
    kind = "read" if name in RESEARCH_READS else "draft"
    assert world.calls == [(kind, name, PROJECT, EXAMPLES[name])]


@pytest.mark.parametrize("name", EXAMPLES)
async def test_deny_in_prompt_and_live_policy(name: str) -> None:
    rule: JsonObject = {"class": "read", "scope": PROJECT, "decision": "deny"}
    if name in RESEARCH_WRITES:
        action = RESEARCH_WRITES[name]
        rule.update({"class": RESEARCH_ACTIONS[action], "action": action})
    world = await _world(rule)
    ctx = world.context(name)
    assert name not in world.offered(ctx)
    with pytest.raises(ToolError, match="policy"):
        await world.guard.before(ctx, world.tools[name], EXAMPLES[name])
    assert not world.calls
    assert not await world.access.approvals(USER)


@pytest.mark.parametrize(
    ("name", "override"),
    [
        ("ideas", {"scope": PROJECT}),
        ("idea", {"id": "invalid"}),
        ("variant", {"id": ID.replace("-", "")}),
        ("search", {"q": "   "}),
        ("backlinks", {"id": 1}),
        ("idea.create", {"slug": "../x"}),
        ("variant.derive", {"change_summary": ""}),
        ("finding.add", {"evidence": []}),
        ("finding.add", {"evidence": [{"kind": "run", "id": ID}] * 2}),
        ("finding.update", {"version": True}),
        ("finding.update", {"evidence": [{"kind": "paper", "id": ID}]}),
        ("claim.update", {"status": "unknown"}),
        ("queue.submit", {"reason": "\x00"}),
        ("queue.reorder", {"item_ids": [ID, ID]}),
        ("queue.reorder", {"revision": -1}),
        ("run.stop", {"reason": "   "}),
        ("baseline.register", {"metrics": {"a": True}}),
        ("baseline.register", {"metrics": {"a": float("inf")}}),
        ("baseline.register", {"source": "reproduced", "eval_set": "test"}),
        ("baseline.register", {"run_id": ID}),
        ("test_eval.request", {"approve": True}),
        ("board.design", {"definition": {}}),
        ("read", {"ref": ""}),
        ("idea.update", {"version": 0}),
        ("idea.update", {"slug": "other"}),
        ("variant.update", {"status": "running"}),
        ("snapshot.create", {"kind": "archive"}),
    ],
)
async def test_invalid_before_approval_and_dispatch(name: str, override: JsonObject) -> None:
    name = "research." + name
    world = await _world()
    ctx = world.context(name)
    args = EXAMPLES[name] | override
    with pytest.raises(ToolError, match="Invalid research arguments"):
        await world.guard.before(ctx, world.tools[name], args)
    with pytest.raises(ToolError, match="Invalid research arguments"):
        await world.tools[name].handler(ctx, args)
    assert not world.calls
    assert not await world.access.approvals(USER)


@pytest.mark.parametrize(
    "scope",
    [
        None,
        ROOT,
        PROJECT + "-other",
        PROJECT + "/project:other",
        PROJECT + "/domain:daily",
        PROJECT + "/**",
        PROJECT + "/../idea",
        PROJECT.replace("research", "daily"),
        PROJECT.replace(str(USER.user_id), ID),
    ],
)
async def test_task_does_not_select_another_project(scope: str | None) -> None:
    world = await _world()
    ctx = replace(world.ctx, task=replace(world.ctx.task, scope_id=scope))
    assert not world.offered(ctx)
    with pytest.raises(ToolError):
        await world.tools["research.ideas"].handler(ctx, {})


async def test_fail_closed_when_ungranted_external_wrong_class_or_no_invocation() -> None:
    world = await _world()
    ctx = world.ctx
    assert set(EXAMPLES).isdisjoint(AGENT_TOOLS)
    assert not ToolRegistry(list(world.tools.values())).for_bot(ctx.bot)
    unnamed = replace(ctx, bot=replace(ctx.bot, tools=[]))
    # Dedicated research projects come with the reads, self-reminders (m32 §0.4) and what the
    # owner reviews before it is kept (0023 §4); queueing and running stay explicit.
    assert world.offered(unnamed) == RESEARCH_READS | REVIEWED | {
        "bot.remind",
        "research.queue.plan",
        "research.weekly.write",
    }
    legacy = f"{ROOT}/project:demo"
    old = replace(
        unnamed,
        task=replace(ctx.task, scope_id=legacy),
        bot=replace(unnamed.bot, projects=[legacy]),
    )
    assert not world.offered(old)
    assert world.offered(replace(old, bot=replace(old.bot, tools=["research.idea"]))) == {
        "research.idea"
    }
    assert world.offered(ctx, permissions=False) == RESEARCH_READS
    name = "research.run.stop"
    tool = world.tools[name]
    for runtime in ("acp", "local_agent"):
        external = replace(ctx, bot=replace(ctx.bot, runtime={"kind": runtime}))
        assert not world.offered(external)
        with pytest.raises(ToolError):
            await world.tools["research.ideas"].handler(external, {})
    with pytest.raises(ToolError):
        await tool.handler(ctx, EXAMPLES[name])
    with pytest.raises(ToolError):
        await tool.handler(replace(unnamed, invocation={"name": name}), EXAMPLES[name])
    for forged in (
        replace(tool, action_class="read"),
        replace(tool, resolves_device=True),
        replace(tool, name="research.launch"),
    ):
        with pytest.raises(ToolError):
            await world.guard.before(world.context(name), forged, EXAMPLES[name])
    assert not world.calls


async def test_locked_test_evaluation_never_bypassed_or_echoed() -> None:
    world = await _world({"class": "job.launch", "decision": "allow"})
    name = "research.test_eval.request"
    ctx = world.context(name)
    pending = await world.guard.before(ctx, world.tools[name], EXAMPLES[name])
    assert pending and pending.wait_on == "approval" and pending.approval_id
    assert pending.question and "private evidence" not in pending.question
    assert PROJECT in pending.question
    assert not world.calls
    with pytest.raises(ToolError, match="interactive"):
        await world.guard.before(ctx, world.tools[name], EXAMPLES[name], interactive=False)


@pytest.mark.parametrize("engine", [False, True])
@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("research.idea.create", '{"slug":"test","title":"sensitive input"}'),
        ("bot.remind", '{"note":"private follow-up","after":60}'),
    ],
)
async def test_model_only_sees_project_grants_and_tool_events_omit_arguments(
    engine: bool, name: str, arguments: str
) -> None:
    world = await _world({"class": "job.move", "action": "research.run.stop", "decision": "deny"})
    ctx = world.ctx
    model = ScriptedModel(
        [
            ModelReply(
                "",
                (CallRef("first", name, arguments),),
                "sim",
            ),
            ModelReply("done", (), "sim"),
        ]
    )
    runtime = AgentRuntime(
        permissions=world.guard if engine else None,
        model=model,
        tasks=world.tasks,
        service=world.service,
        registry=ToolRegistry(list(world.tools.values())),
        clock=FakeClock(NOW),
    )
    handle = RunHandle(USER, ctx.bot, ctx.task, ctx.run)
    events = [event async for event in runtime.execute(handle)]
    assert {t.name for t in model.calls[0].tools} == (
        set(EXAMPLES) - {"research.run.stop"} if engine else RESEARCH_READS
    )
    assert "sensitive input" not in repr(events)
    assert "private follow-up" not in repr(events)
    assert bool(world.calls) == engine
    if engine:
        assert world.calls[0][:3] == ("draft", name, PROJECT)
        assert model.calls[1].messages[-1].trust == "untrusted"


async def test_stale_policy_and_tainted_run_cannot_write_unreviewed() -> None:
    world = await _world()
    # What only waits for the owner to read it is kept as a suggestion either way (0023 §4).
    kept = "research.idea.create"
    tainted = replace(world.context(kept), trust="untrusted")
    assert await world.guard.before(tainted, world.tools[kept], EXAMPLES[kept]) is None
    name = "research.queue.reorder"
    ctx = world.context(name)
    assert await world.guard.before(ctx, world.tools[name], EXAMPLES[name]) is None
    pending = await world.guard.before(
        replace(ctx, trust="untrusted"), world.tools[name], EXAMPLES[name]
    )
    assert pending and pending.approval_id
    await world.bots.update(USER, BOT, BotChanges(name="Changed"), None, NOW)
    with pytest.raises(ToolError, match="policy"):
        await world.guard.before(ctx, world.tools[name], EXAMPLES[name])
    assert not world.calls


async def test_running_acp_cannot_invoke_research_directly() -> None:
    world = await _world()
    device = UUID(int=99)
    runtime: JsonObject = {
        "kind": "acp",
        "device_id": str(device),
        "agent": "codex",
        "cwd": "/project",
    }
    await world.bots.update(USER, BOT, BotChanges(runtime=runtime), None, NOW)
    mcp = AgentToolCalls(
        ToolRegistry(list(world.tools.values())),
        world.tasks,
        world.bots,
        FakeClock(NOW),
        world.events.unit_of_work,
        access=world.access,
        permissions=world.guard,
    )
    run = world.ctx.run
    catalog = await mcp.call(USER, device, run.id, run.lease_epoch, "mantle.tools", {})
    assert catalog.ok and "research." not in catalog.content
    for name, args in EXAMPLES.items():
        refused = await mcp.call(USER, device, run.id, run.lease_epoch, name, args)
        assert not refused.ok and refused.error == "This tool is not available to agents"
    assert not world.calls


async def _device_world(
    *, rule: JsonObject | None = None, tools: tuple[str, ...] | None = None
) -> tuple[World, AgentToolCalls, UUID, asyncio.Queue[Any]]:
    """The same bot and project, now run by an agent on the owner's laptop."""
    world = await _world(rule)
    laptop = UUID(int=99)
    runtime: JsonObject = {
        "kind": "acp",
        "device_id": str(laptop),
        "agent": "codex",
        "cwd": "/project",
    }
    changes = BotChanges(runtime=runtime, allowed_devices=(laptop,))
    if tools is not None:
        changes = replace(changes, tools=tools)
    bot = await world.bots.update(USER, BOT, changes, None, NOW)
    run = await world.tasks.claim_run(USER, world.ctx.run.id, NOW, device_id=laptop)
    assert run
    await world.tasks.checkpoint(USER, run.id, {"acp_active_version": bot.version}, None)
    run = await world.tasks.get_run(USER, run.id)
    assert run
    world.ctx = replace(world.ctx, bot=bot, run=run)
    questions, updates = AgentQuestions(), asyncio.Queue[Any]()
    questions.open(USER, run, updates)
    mcp = AgentToolCalls(
        ToolRegistry(list(world.tools.values())),
        world.tasks,
        world.bots,
        FakeClock(NOW),
        world.events.unit_of_work,
        access=world.access,
        permissions=world.guard,
        questions=questions,
    )
    return world, mcp, laptop, updates


@pytest.mark.parametrize("name", sorted({*REVIEWED, WEEKLY_WRITE}))
async def test_a_draft_is_asked_about_once_when_the_owner_reads_it(name: str) -> None:
    # The library shows all of it before it is kept, so what the bot read is no reason to ask.
    world, mcp, laptop, _ = await _device_world()
    run = world.ctx.run
    key = (USER, laptop, run.id, run.lease_epoch)
    saved = await mcp.call(*key, "mantle." + name, EXAMPLES[name])
    assert saved.ok and "pending confirmation" in saved.content
    assert world.calls == [("draft", name, PROJECT, EXAMPLES[name])]
    assert not await world.access.approvals(USER)


@pytest.mark.parametrize("decision", ("ask", "deny"))
async def test_the_owners_own_rule_for_drafts_still_applies(decision: str) -> None:
    world, mcp, laptop, _ = await _device_world(
        rule={"class": "record.write", "decision": decision}
    )
    run = world.ctx.run
    key = (USER, laptop, run.id, run.lease_epoch)
    result = await mcp.call(*key, "mantle." + DOC_DRAFT, EXAMPLES[DOC_DRAFT])
    assert not world.calls
    assert ("Waiting for the owner" in result.content) == (decision == "ask") == result.ok


@pytest.mark.parametrize("name", [n for n in RESEARCH_WRITES if n not in {*REVIEWED, WEEKLY_WRITE}])
async def test_a_local_agent_proposes_after_the_owner_agrees(name: str) -> None:
    world, mcp, laptop, updates = await _device_world()
    run = world.ctx.run
    key = (USER, laptop, run.id, run.lease_epoch)
    catalog = await mcp.call(*key, "mantle.tools", {})
    assert "mantle." + name in {row["name"] for row in json.loads(catalog.content)}
    assert not (await mcp.call(*key, "mantle." + name, EXAMPLES[name] | {"scope": PROJECT})).ok
    asked = await mcp.call(*key, "mantle." + name, EXAMPLES[name])
    assert asked.ok and "Waiting for the owner" in asked.content and not world.calls
    (review,) = await world.access.approvals(USER)
    assert mcp.questions
    mcp.questions.close(USER, run, updates)
    assert not (await mcp.resume(USER, laptop, run, review.id)).ok and not world.calls
    await world.access.decide(USER, review.id, True, False, UUID(int=900), NOW)
    told = await mcp.resume(USER, laptop, run, review.id)
    assert told.ok and told.note and "pending confirmation" in told.note
    assert world.calls == [("draft", name, PROJECT, EXAMPLES[name])]


async def test_a_local_agent_proposes_only_what_it_was_given() -> None:
    kept = "research.queue.submit"
    world, mcp, laptop, _ = await _device_world(tools=(kept,))
    run = world.ctx.run
    key = (USER, laptop, run.id, run.lease_epoch)
    names = {row["name"] for row in json.loads((await mcp.call(*key, "mantle.tools", {})).content)}
    # As for a built-in bot, the project brings self-reminders and suggestions along.
    given = REVIEWED | {kept, "bot.remind", "research.queue.plan", "research.weekly.write"}
    assert names & {"mantle." + n for n in RESEARCH_WRITES} == {"mantle." + n for n in given}
    for name in set(RESEARCH_WRITES) - given:
        assert not (await mcp.call(*key, "mantle." + name, EXAMPLES[name])).ok
    # The archive is read through the pinned route of a running invocation only.
    assert not (await mcp.call(*key, "mantle.research.ideas", {})).ok
    assert not world.calls and not await world.access.approvals(USER)


async def test_a_proposal_must_come_from_the_bots_own_device() -> None:
    world, _, laptop, _ = await _device_world()
    name = "research.idea.create"
    tool, args = world.tools[name], EXAMPLES[name]
    own = replace(
        world.ctx,
        trust="untrusted",
        tainted_by=(f"device:{laptop}",),
        invocation={"mcp": name, "args": args},
    )
    assert name in world.offered(own)
    for call in (
        replace(own, trust="internal"),
        replace(own, tainted_by=(f"device:{ID}",)),
        replace(own, invocation=None),
        replace(own, invocation={"name": name}),
        replace(own, invocation={"mcp": "research.run.stop"}),
        replace(own, task=replace(own.task, scope_id=ROOT)),
    ):
        with pytest.raises(ToolError, match="unavailable"):
            await tool.handler(call, args)
    assert not world.calls
    denied, mcp, laptop, _ = await _device_world(
        rule={
            "class": RESEARCH_ACTIONS[RESEARCH_WRITES[name]],
            "action": RESEARCH_WRITES[name],
            "decision": "deny",
        }
    )
    run = denied.ctx.run
    assert not (await mcp.call(USER, laptop, run.id, run.lease_epoch, "mantle." + name, args)).ok
    assert not denied.calls and not await denied.access.approvals(USER)
