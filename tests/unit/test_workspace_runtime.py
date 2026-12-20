"""W-01. Workspace defaults cannot replace project grants or survive revocation."""

from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.research_tools import RESEARCH_READS, build_research_tools
from mantle.runtime.tools import Tool, ToolRegistry
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.learning_protocol import LearningNotFound
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot
from tests.unit import test_acp_skill_tools as acp
from tests.unit import test_duty_runner as duties
from tests.unit import test_learning_duties as rewrite
from tests.unit import test_learning_inquiry as inquiry
from tests.unit import test_research_tools as research
from tests.unit.test_duty_runner import duty as duty

NOW = research.NOW
KEYS = ("research", "learning", "daily")


async def _store(ctx: TenantContext, bot_id: UUID, key: str) -> FakeWorkspaceStore:
    store = FakeWorkspaceStore({(ctx.user_id, bot_id)})
    defaults = tuple(
        Workspace(
            UUID(int=i + 50),
            k,
            f"user:{ctx.user_id}/domain:{k}",
            k,
            k,
            i,
            False,
            {},
            1,
            (WorkspaceBot(bot_id, True),) if k == key else (),
        )
        for i, k in enumerate(KEYS)
    )
    await store.ensure(ctx, defaults, NOW)
    return store


async def _change(
    store: FakeWorkspaceStore, ctx: TenantContext, key: str, bot: UUID | None = None
) -> None:
    rows = await store.list_workspaces(ctx)
    row = next(w for w in rows if w.key == key)
    members = (WorkspaceBot(bot, True),) if bot else ()
    await store.replace_bots(ctx, row.id, row.version, members, NOW)


async def test_saved_membership_switch_and_removal_never_grant_project_access() -> None:
    service = await inquiry.setup_inquiry()
    user, coach = inquiry.ME, inquiry.COACH
    bot = await service.bots.get(user, coach)
    assert bot is not None
    bot = replace(bot, tools=[])
    store = await _store(user, coach, "learning")
    graph = Tool("learning.graph", "", {}, "read", AsyncMock())
    daily = Tool("daily.capture", "", {}, "record.write", AsyncMock())
    registry = ToolRegistry([graph, daily], workspaces=store)
    assert await registry.available_for(user, bot) == [graph]
    # Adding a second membership cannot grant a daily project. Nor can another
    # user's daily project, a similar key, or a nested domain in a project path.
    await _change(store, user, "daily", coach)
    other = TenantContext(UUID(int=999))
    bot = replace(
        bot,
        projects=[
            *bot.projects,
            f"user:{other.user_id}/domain:daily/project:hub",
            f"user:{user.user_id}/domain:daily-other/project:hub",
            f"user:{user.user_id}/project:x/domain:daily",
        ],
    )
    assert await registry.available_for(user, bot) == [graph]
    assert await registry.available_for(other, bot) == []
    bot = replace(bot, projects=[*bot.projects, f"user:{user.user_id}/domain:daily/project:hub"])
    assert await registry.available_for(user, bot) == [daily, graph]
    await _change(store, user, "learning")
    assert await registry.available_for(user, bot) == [daily]
    await _change(store, user, "daily")
    assert not await registry.available_for(user, bot)
    # No persisted configuration yet: fall back to the bot's own project paths.
    legacy = ToolRegistry([graph, daily], workspaces=FakeWorkspaceStore())
    assert await legacy.available_for(user, bot) == [daily, graph]
    # Explicit tools are independent of workspace defaults.
    explicit = replace(bot, tools=[graph.name])
    assert await registry.available_for(user, explicit) == [graph]
    assert await registry.available_for(other, explicit) == []


@pytest.mark.parametrize("when", ["before", "during"])
async def test_research_default_revoked_in_flight_on_native(when: str) -> None:
    world = await research._world()
    ctx = replace(world.ctx, bot=replace(world.ctx.bot, tools=[]))
    store = await _store(ctx.tenant, ctx.bot.id, "research")

    async def revoke(*args: object) -> str:
        await _change(store, ctx.tenant, "research")
        return "late private response"

    read = AsyncMock(side_effect=revoke)
    registry = ToolRegistry(build_research_tools(read), workspaces=store)
    model = ScriptedModel(
        [
            ModelReply("", (CallRef("query", "research.ideas", "{}"),), "demo"),
            ModelReply("done", (), "demo"),
        ]
    )
    runtime = AgentRuntime(
        registry=registry,
        model=model,
        tasks=world.tasks,
        service=world.service,
        clock=FakeClock(NOW),
    )
    handle = RunHandle(ctx.tenant, ctx.bot, ctx.task, ctx.run)
    async for event in runtime.execute(handle):
        if when == "before" and event.kind == "tool_call":
            await _change(store, ctx.tenant, "research")
    assert {t.name for t in model.calls[0].tools} == RESEARCH_READS
    assert read.await_count == int(when == "during")
    assert "late private response" not in str(model.calls[1].messages)
    assert not await registry.available_for(ctx.tenant, ctx.bot, context=ctx, now=NOW)


async def test_acp_revocation_drops_an_in_flight_automatic_research_read() -> None:
    store = await _store(acp.ALICE, acp.BOT, "research")

    async def revoke(*args: object) -> str:
        await _change(store, acp.ALICE, "research")
        return "late private response"

    read = AsyncMock(side_effect=revoke)
    registry = ToolRegistry(build_research_tools(read), workspaces=store)
    case, calls = await acp._setup(registry=registry)
    run = case.call.run
    await case.tasks.checkpoint(
        acp.ALICE, run.id, {"acp_active_version": case.call.bot.version}, None
    )
    reads = await calls.prepare_reads(case.call, acp.LAPTOP)
    assert reads and "mantle.research.ideas" in reads.tools
    await calls.open_reads(reads)
    key = (acp.ALICE, acp.LAPTOP, run.id, run.lease_epoch)
    reply = await calls.call(*key, "mantle.research.ideas", {})
    read.assert_awaited_once()
    assert not reply.ok and "late private response" not in str(reply)
    assert not (await calls.call(*key, "mantle.tools", {})).ok
    calls.close_reads(reads)
    refreshed = await calls.prepare_reads(case.call, acp.LAPTOP)
    assert refreshed and not any(name.startswith("mantle.research.") for name in refreshed.tools)


async def test_question_rechecks_workspace_while_waiting_for_a_reply() -> None:
    service = await inquiry.setup_inquiry()
    user, bot = inquiry.ME, inquiry.COACH
    store = service.workspaces = await _store(user, bot, "daily")

    async def revoke(*args: object) -> str:
        await _change(store, user, "learning")
        return "late"

    caller = service.answer = AsyncMock(side_effect=revoke)
    args = (user, inquiry.BOOK, bot, inquiry.ANCHOR, 1, "解释", [])
    with pytest.raises(LearningNotFound):
        await service.ask(*args)
    caller.assert_not_awaited()
    await _change(store, user, "learning", bot)
    with pytest.raises(LearningNotFound):
        await service.ask(*args)
    caller.assert_awaited_once()


async def test_rewrite_selection_rechecks_workspace_before_persisting() -> None:
    service, section, target = await rewrite._rewrite_setup()
    me, writer = rewrite.ME, rewrite._WRITER
    store = service.workspaces = await _store(me, writer, "learning")
    data = await service.prepare(me, rewrite._REWRITE, target, rewrite._PIN)
    await _change(store, me, "learning")
    with pytest.raises(LearningNotFound):
        await service.prepare(me, rewrite._REWRITE, target, rewrite._PIN)
    with pytest.raises(LearningNotFound):
        await service.write(
            me,
            rewrite._REWRITE,
            target,
            data,
            {**target, "block_idx": 1, "edited": "New"},
            "Writer",
        )
    assert not await service.marks.store.edits(me, section.id)


@pytest.mark.parametrize("kind", ["native", "acp"])
async def test_rewrite_revoked_while_queued_never_dispatches(
    duty: duties.DutyFixture, kind: str
) -> None:
    me = duties.ME
    runner, bot, pending, plan, model, device = duty
    writer = await runner.bots.update(
        me,
        bot.id,
        BotChanges(
            projects=(f"user:{me.user_id}/domain:learning/project:hub",), runtime={"kind": kind}
        ),
        bot.version,
        runner.clock.now(),
    )
    store = runner.workspaces = await _store(me, writer.id, "learning")
    await runner.tasks.assign(me, "learning.rewrite", writer.id, runner.clock.now())
    pinned = await runner.tasks.create(
        me,
        replace(
            pending,
            id=UUID(int=31),
            duty="learning.rewrite",
            input={
                "block": {"text": "private"},
                "bot_version": writer.version,
                "request": {"bot_id": str(writer.id)},
            },
        ),
    )
    await _change(store, me, "learning")
    assert (await runner.execute(me, pinned, plan)).status == "failed"
    assert not model.calls
    device.assert_not_awaited()


async def test_native_profile_uses_matching_domain_and_pins_budget_selection_for_this_run():
    from test_agent_runtime import _reply, _run, _world

    from mantle.runtime.agent import RunPrompt, workspace_profile
    from mantle.runtime.model import Message

    world = await _world([_reply("Done.")])
    ctx, bot = world.handle.tenant, world.handle.bot
    store = await _store(ctx, bot.id, "research")
    research, learning, _ = await store.list_workspaces(ctx)
    first = await store.update(ctx, replace(research, settings={"routing.profile": "fast"}), NOW)
    await store.update(ctx, replace(learning, settings={"routing.profile": "vision"}), NOW)
    assert await workspace_profile(ctx, bot, learning.scope_id, store) == "chat"
    await store.replace_bots(ctx, learning.id, 2, (WorkspaceBot(bot.id),), NOW)
    assert await workspace_profile(ctx, bot, learning.scope_id + "/project:hub", store) == "vision"
    assert await workspace_profile(ctx, bot, None, store) == "fast"
    assert await workspace_profile(ctx, bot, f"user:{ctx.user_id}/project:other", store) == "chat"
    for runtime, expected in [
        ({"kind": "native", "profile": "specific"}, "specific"),
        ({"kind": "acp"}, "chat"),
        ({"kind": "local_agent"}, "chat"),
    ]:
        assert await workspace_profile(ctx, replace(bot, runtime=runtime), None, store) == expected

    async def prepare(handle, query, tools):
        profile = await workspace_profile(ctx, bot, research.scope_id, store)
        await store.update(ctx, replace(first, settings={"routing.profile": "chat"}), NOW)
        return RunPrompt((Message("user", "Go"),), routing_profile=profile)

    world.runtime._prepare_prompt = prepare
    assert (await _run(world))[-1].kind == "done"
    assert world.model.calls[0].profile == "fast"
    assert await workspace_profile(ctx, bot, None, store) == "chat"
