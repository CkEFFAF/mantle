"""Real permission gate, lease, candidate inbox and archive, without external calls."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from itertools import count
from typing import Any
from uuid import UUID

import pytest
from research_fixtures import NOW, uid
from test_research_candidates_store import BOT, EXPIRES, NESTED, NESTED_RUN, PROJECT
from test_research_candidates_store import candidate_db as candidate_db
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.gateway.research_tools import project_tools
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.research_policy import RESEARCH_READS, RESEARCH_WRITES
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolRegistry, ToolResult
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_protocol import Idea
from mantle.substrate.tasks import PostgresTaskStore

pytestmark = pytest.mark.integration

CREATE = "research.idea.create"
ARGS: JsonObject = {"slug": "new-idea", "title": "private proposal"}
PROJECT_IDEAS = [uid(880), uid(881), uid(893)]


@dataclass
class Project:
    database: Database
    clock: FakeClock
    bots: PostgresBotStore
    events: PostgresEventLog
    tools: dict[str, Tool]
    ctx: ToolContext
    runtime: AgentRuntime

    async def invoke(self, name: str, args: JsonObject) -> ToolResult:
        ctx = self.ctx
        handle = RunHandle(ctx.tenant, ctx.bot, ctx.task, ctx.run)
        return await self.runtime._call_tool(
            handle, self.tools, CallRef("call", name, json.dumps(args)), "internal", set()
        )


@pytest.fixture
async def project(candidate_db: Database) -> AsyncIterator[Project]:
    db = candidate_db
    clock = FakeClock(NOW)
    serial = count(830)

    def ids() -> UUID:
        return uid(next(serial))

    events = PostgresEventLog(db, clock)
    bots = PostgresBotStore(db, events)
    tasks = PostgresTaskStore(db, events)
    bot = await bots.update(
        ALICE,
        BOT,
        BotChanges(
            tools=tuple(sorted(RESEARCH_WRITES)), permission_mode={"preset": "custom", "rules": []}
        ),
        1,
        NOW,
    )
    run = await tasks.get_run(ALICE, NESTED_RUN)
    assert run
    task = await tasks.get(ALICE, run.task_id)
    assert task
    ctx = ToolContext(ALICE, bot, task, run)
    tools = project_tools(db, clock, ids, events, bots, tasks, proposals=True)
    assert {
        t.name for t in project_tools(db, clock, ids, events, bots, tasks, proposals=False)
    } == RESEARCH_READS
    guard = ToolPermissions(
        PermissionEngine(bots, events, clock), PostgresDeviceAccessStore(db, clock), clock, ids, 60
    )
    runtime = AgentRuntime(
        model=ScriptedModel([]),
        tasks=tasks,
        service=TaskService(tasks, clock, ids),
        registry=ToolRegistry(tools),
        clock=clock,
        permissions=guard,
    )
    try:
        yield Project(db, clock, bots, events, {t.name: t for t in tools}, ctx, runtime)
    finally:
        async with db.tenant_transaction(ALICE) as conn:
            await conn.execute(
                "DELETE FROM public.research_ideas WHERE owner_id=$1 AND id=ANY($2::uuid[])",
                ALICE.user_id,
                PROJECT_IDEAS,
            )


async def test_native_dispatch_creates_only_one_private_candidate(project: Project) -> None:
    store = PostgresCandidateStore(project.database)
    direct = replace(project.ctx, invocation={"name": CREATE, "arguments": json.dumps(ARGS)})
    with pytest.raises(ToolError):
        await project.tools[CREATE].handler(direct, ARGS)
    assert not await store.candidates(ALICE, NESTED)
    first = await project.invoke(CREATE, ARGS)
    assert first.ok and first.trust == "untrusted" and "pending" in first.content
    assert first == await project.invoke(CREATE, ARGS)
    (item,) = await store.candidates(ALICE, NESTED)
    assert item.proposal == ARGS and item.status == "pending" and str(item.id) in first.content
    assert not await PostgresResearchStore(project.database).ideas(ALICE, NESTED)
    assert not await store.candidates(ALICE, PROJECT)
    assert not await store.candidates(BOB, NESTED)
    events = await project.events.list(ALICE, scope_id=NESTED)
    assert [e.payload for e in events if e.type == "research.candidate.changed"] == [
        {"id": str(item.id)}
    ]
    actions = await PostgresActionStore(project.database).page(
        ALICE, scope=NESTED, actor="bot", before=None, limit=10
    )
    assert [(a.action, a.actor_id) for a in actions] == [("research.candidate.propose", BOT)]
    assert "private proposal" not in repr((events, actions, first))


async def test_inspection_limits_results_to_the_actual_task_project(project: Project) -> None:
    archive = PostgresResearchStore(project.database)
    await archive.save_idea(
        ALICE, Idea(uid(880), NESTED, "one", "Published idea", "/hidden/path"), NOW
    )
    await archive.save_idea(ALICE, Idea(uid(881), PROJECT, "two", "Foreign idea"), NOW)
    checks: tuple[tuple[str, JsonObject], ...] = (
        ("research.ideas", {}),
        ("research.search", {"q": "idea"}),
        ("research.idea", {"id": str(uid(880))}),
    )
    for name, args in checks:
        result = await project.invoke(name, args)
        assert result.ok and result.trust == "untrusted"
        assert result.content.startswith("- ") and str(uid(880)) in result.content
        assert "Published idea" in result.content and "Foreign idea" not in result.content
        assert "hidden" not in result.content
    denied = await project.invoke("research.idea", {"id": str(uid(881))})
    assert not denied.ok and denied.content == "Research tool unavailable."


async def test_no_use_after_revocation_or_lease_change(project: Project) -> None:
    ctx = project.ctx
    inspect = project.tools["research.ideas"]
    for invalid in (
        replace(ctx, tenant=BOB),
        replace(ctx, task=replace(ctx.task, scope_id=NESTED)),
        replace(ctx, run=replace(ctx.run, lease_epoch=ctx.run.lease_epoch + 1)),
        replace(ctx, run=replace(ctx.run, device_id=uid(889))),
        replace(ctx, bot=replace(ctx.bot, tools=[])),
    ):
        with pytest.raises(ToolError):
            await inspect.handler(invalid, {})
    await project.bots.update(ALICE, BOT, BotChanges(tools=()), ctx.bot.version, NOW)
    with pytest.raises(ToolError):
        await inspect.handler(ctx, {})
    assert not (await project.invoke(CREATE, ARGS)).ok
    assert not await PostgresCandidateStore(project.database).candidates(ALICE, NESTED)


async def test_invalid_inputs_and_expired_lease_have_no_side_effects(project: Project) -> None:
    checks: tuple[tuple[str, JsonObject], ...] = (
        (
            "research.board.design",
            {
                "board_id": str(uid(884)),
                "version": 1,
                "definition": {"widgets": [], "private": "hidden"},
            },
        ),
        ("research.snapshot.create", {"kind": "table", "spec": {"rows": [], "private": "hidden"}}),
        (
            "research.variant.derive",
            {
                "idea_id": str(uid(885)),
                "parent_id": str(uid(886)),
                "slug": "private",
                "title": "hidden",
                "change_summary": "hidden",
            },
        ),
    )
    for name, args in checks:
        result = await project.invoke(name, args)
        assert not result.ok and "hidden" not in result.content
    project.clock.advance(EXPIRES - NOW)
    checks = (("research.ideas", {}), (CREATE, ARGS))
    for name, args in checks:
        assert not (await project.invoke(name, args)).ok
    assert not await PostgresCandidateStore(project.database).candidates(ALICE, NESTED)


async def test_device_catalog_reads_the_real_archive_only_during_invocation(
    project: Project,
) -> None:
    db = project.database
    device = uid(891)
    ctx = project.ctx
    bot = await project.bots.update(
        ALICE,
        BOT,
        BotChanges(
            allowed_devices=(device,),
            runtime={"kind": "acp", "device_id": str(device), "agent": "codex", "cwd": "/work"},
        ),
        ctx.bot.version,
        NOW,
    )
    tasks = PostgresTaskStore(db, project.events)
    await tasks.checkpoint(ALICE, ctx.run.id, {"acp_active_version": bot.version}, None)
    run = await tasks.get_run(ALICE, ctx.run.id)
    assert run
    calls = AgentToolCalls(
        ToolRegistry(list(project.tools.values())),
        tasks,
        project.bots,
        project.clock,
        db.unit_of_work,
        permissions=ToolPermissions(
            PermissionEngine(project.bots, project.events, project.clock),
            PostgresDeviceAccessStore(db, project.clock),
            project.clock,
            lambda: uid(892),
            60,
        ),
    )
    call = replace(ctx, bot=bot, run=run, trust="untrusted", tainted_by=(f"device:{device}",))
    reads = await calls.prepare_reads(call, device)
    assert reads
    await calls.open_reads(reads)
    await PostgresResearchStore(db).save_idea(
        ALICE, Idea(uid(893), NESTED, "real", "Real archive"), NOW
    )
    key = (ALICE, device, run.id, run.lease_epoch)
    result = await calls.call(*key, "mantle.research.ideas", {})
    assert result.ok and "Real archive" in result.content
    assert not (await calls.call(*key, "mantle." + CREATE, ARGS)).ok
    calls.close_reads(reads)
    assert not (await calls.call(*key, "mantle.research.ideas", {})).ok


@pytest.mark.parametrize("held", [False, True])
async def test_a_local_agent_leaves_one_candidate_after_the_owner_agrees(
    project: Project, held: bool
) -> None:
    db, ctx, device = project.database, project.ctx, uid(891)
    bot = await project.bots.update(
        ALICE,
        BOT,
        BotChanges(
            allowed_devices=(device,),
            runtime={"kind": "acp", "device_id": str(device), "agent": "codex", "cwd": "/work"},
        ),
        ctx.bot.version,
        NOW,
    )
    tasks = PostgresTaskStore(db, project.events)
    await tasks.checkpoint(ALICE, ctx.run.id, {"acp_active_version": bot.version}, None)
    run = await tasks.get_run(ALICE, ctx.run.id)
    assert run
    access = PostgresDeviceAccessStore(db, project.clock)
    questions, updates = AgentQuestions(), asyncio.Queue[Any]()
    calls = AgentToolCalls(
        ToolRegistry(list(project.tools.values())),
        tasks,
        project.bots,
        project.clock,
        db.unit_of_work,
        permissions=ToolPermissions(
            PermissionEngine(project.bots, project.events, project.clock),
            access,
            project.clock,
            lambda: uid(894),
            60,
        ),
        access=access,
        questions=questions,
        approval_wait_s=20.0 if held else 0.0,
    )
    questions.open(ALICE, run, updates)
    key = (ALICE, device, run.id, run.lease_epoch)
    assert not (await calls.call(BOB, *key[1:], "mantle." + CREATE, ARGS)).ok
    store = PostgresCandidateStore(db)
    if held:  # The owner answers while the agent's turn holds on.
        waiting_call = asyncio.create_task(calls.call(*key, "mantle." + CREATE, ARGS))
        card = await asyncio.wait_for(updates.get(), 10)
        assert card.data == {"approval_id": str(uid(894)), "live": True}
        assert not await store.candidates(ALICE, NESTED)
        await access.decide(ALICE, uid(894), True, False, uid(895), NOW)
        done = await waiting_call
        assert done.ok and "No research action executed" in done.content
        (item,) = await store.candidates(ALICE, NESTED)
        assert item.proposal == ARGS and questions.active(ALICE, run)
        return
    asked = await calls.call(*key, "mantle." + CREATE, ARGS)
    assert asked.ok and "Waiting for the owner" in asked.content
    assert not await store.candidates(ALICE, NESTED)
    result = updates.get_nowait()
    assert result.approval_id == uid(894)
    questions.close(ALICE, run, updates)
    await access.decide(ALICE, uid(894), True, False, uid(895), NOW)
    checkpoint = {**run.checkpoint, "approval_id": str(uid(894)), "mcp_pending": True}
    await tasks.checkpoint(ALICE, run.id, checkpoint, None)
    waiting = await tasks.get_run(ALICE, run.id)
    assert waiting
    told = await calls.resume(ALICE, device, waiting, uid(894))
    assert told.ok, told.content
    (item,) = await store.candidates(ALICE, NESTED)
    assert item.proposal == ARGS and item.status == "pending"
    assert not await PostgresResearchStore(db).ideas(ALICE, NESTED)
    assert not (await calls.resume(ALICE, device, waiting, uid(894))).ok
