"""W-02. Memory defaults are scoped to the current workspace and guarded by bot policy."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.context.protocol import KnowledgeBoundary
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.gateway.context_compilation import ContextCompilation
from mantle.gateway.context_recall import ContextRecall
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.memory_defaults import read_roots
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolContext, ToolError, ToolRegistry
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.context_protocol import ContextPiece, ContextSource
from mantle.substrate.memory_protocol import MemoryStore
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from tests.unit.test_research_tools import BOT, NOW, PROJECT, ROOT, USER, World, _world
from tests.unit.test_workspace_runtime import _store

OTHER = ROOT + "/domain:learning/project:hub"
FOREIGN = f"user:{UUID(int=502)}/domain:research/project:hub"
GROUP = f"group:{UUID(int=505)}/project:team"
READ = "memory.read_scopes"
WRITE = "memory.write_scope"
RECALL = "memory.recall"
REMEMBER = "memory.remember"
ARGS: JsonObject = {"kind": "fact", "content": "private note"}


async def _settings(store: FakeWorkspaceStore, values: JsonObject) -> None:
    row = next(w for w in await store.list_workspaces(USER) if w.key == "research")
    await store.update(USER, replace(row, settings=values), NOW)


async def _setup(
    overrides: JsonObject,
    policy: JsonObject | None = None,
    *,
    source: ContextSource | None = None,
) -> tuple[World, FakeWorkspaceStore, AsyncMock, ToolRegistry]:
    world = await _world(policy)
    clock = FakeClock(NOW)
    bot = await world.bots.update(
        USER, BOT, BotChanges(tools=(RECALL, REMEMBER), projects=(PROJECT, OTHER)), None, NOW
    )
    world.ctx = replace(world.ctx, bot=bot)
    store = await _store(USER, BOT, "research")
    await _settings(store, overrides)
    memory = AsyncMock(spec=MemoryStore)
    memory.remember.return_value = SimpleNamespace(id=UUID(int=502))
    memory.list_items.return_value = []
    memory.recall.return_value = []
    ids = iter(UUID(int=i) for i in range(5000, 5500)).__next__
    world.guard = ToolPermissions(
        PermissionEngine(world.bots, world.events, clock),
        world.access,
        clock,
        ids,
        60,
        workspaces=store,
    )
    tools = build_core_tools(
        memory=memory,
        records=AsyncMock(),
        refs=AsyncMock(),
        tasks=world.tasks,
        ids=ids,
        clock=clock,
        workspaces=store,
        context_recall=ContextRecall(source, world.bots, clock) if source is not None else None,
    )
    return world, store, memory, ToolRegistry(tools, workspaces=store)


def _piece(key: int, path: str) -> ContextPiece:
    return ContextPiece(
        UUID(int=key), path, "fact", f"memory-{key}", f"memory:{key}", "trusted", NOW, text_rank=key
    )


async def test_compilation_intersects_roots_without_losing_explicit_access() -> None:
    source = AsyncMock(spec=ContextSource)
    project, other, personal = _piece(1, PROJECT), _piece(2, OTHER), _piece(3, ROOT)
    source.candidates.return_value = (project, other, personal)
    world, store, memory, _ = await _setup(
        {READ: [ROOT, ROOT + "/domain:research", PROJECT, FOREIGN]}, source=source
    )
    bot = world.ctx.bot
    refs = AsyncMock()
    refs.pins.return_value = []
    compiler = ContextCompilation(
        source=source,
        conversations=AsyncMock(),
        memory=memory,
        refs=refs,
        records=AsyncMock(),
        scopes=AsyncMock(),
        workspaces=store,
        clock=FakeClock(NOW),
    )

    async def compile_for(scope: str | None):
        return await compiler.prepare(
            USER,
            bot,
            query="memory",
            instructions="test",
            window_tokens=4000,
            output_tokens=256,
            scope_id=scope,
        )

    selected = await compile_for(PROJECT + "/task:one")
    search = source.candidates.await_args.args[1]
    assert search.include_personal and search.roots == (PROJECT,)
    assert selected.candidates == (project, personal)
    assert selected.boundary.proximity(OTHER)
    assert read_roots(USER, bot, {READ: [PROJECT + "/doc:one", OTHER + "/task:next"]}) == (
        OTHER + "/task:next",
        PROJECT + "/doc:one",
    )
    assert read_roots(USER, bot, {READ: [ROOT, FOREIGN, PROJECT + "-extra"]}) == ()
    # Another domain does not inherit a primary workspace override.
    switched = await compile_for(OTHER)
    assert switched.candidates == (project, other, personal)
    await _settings(store, {READ: []})
    primary = await compile_for(None)
    assert primary.candidates == (personal,)
    assert source.candidates.await_args.args[1].roots == ()


async def test_default_recall_filters_before_ranking_and_on_refit_but_explicit_survives() -> None:
    source = AsyncMock(spec=ContextSource)
    pieces = (_piece(1, PROJECT), _piece(2, OTHER), _piece(3, ROOT))
    source.candidates.return_value = pieces
    source.visible_pieces.return_value = tuple(replace(p, text_rank=None) for p in pieces)
    world, store, _, registry = await _setup({READ: [PROJECT]}, source=source)
    recall = registry.get(RECALL)
    assert recall
    args: JsonObject = {"query": "memory"}
    ctx = await recall.prepare(world.ctx, args)
    assert ctx.memory_roots == (PROJECT,)
    result = await recall.handler(ctx, args)
    assert result.recall and {p.scope_id for p in result.recall.pieces} == {ROOT, PROJECT}
    assert source.candidates.await_args.args[1].roots == (PROJECT,)
    explicit = {**args, "scope": OTHER}
    chosen = await recall.handler(await recall.prepare(world.ctx, explicit), explicit)
    assert chosen.recall and chosen.recall.pieces == (pieces[1],)
    assert not source.candidates.await_args.args[1].include_personal
    with pytest.raises(ToolError):
        await recall.handler(world.ctx, {**args, "scope": FOREIGN})
    await _settings(store, {READ: []})
    with pytest.raises(ToolError, match="changed"):
        await recall.handler(ctx, args)
    refit = ContextRecall(source, world.bots, FakeClock(NOW))
    b = KnowledgeBoundary(USER.user_id, ctx.bot.scope_id, tuple(ctx.bot.projects), memory_roots=())
    assert (await refit.refresh(USER, b, result.recall)).pieces == (pieces[2],)
    assert (await refit.refresh(USER, b, chosen.recall)).pieces == (pieces[1],)


async def test_legacy_recall_binds_personal_exactly_and_keeps_policy_denials() -> None:
    world, _, memory, registry = await _setup(
        {READ: [PROJECT]}, {"class": "read", "scope": OTHER, "decision": "deny"}
    )
    tool = registry.get(RECALL)
    assert tool
    args: JsonObject = {"query": "test"}
    prepared = await tool.prepare(world.ctx, args)
    assert await world.guard.before(prepared, tool, args) is None
    await tool.handler(prepared, args)
    assert [(q.args[1].scopes, q.args[1].descendants) for q in memory.recall.await_args_list] == [
        ((ROOT,), False),
        ((PROJECT,), True),
    ]
    with pytest.raises(ToolError, match="policy"):
        await world.guard.before(world.ctx, tool, {**args, "scope": OTHER})


async def test_implicit_write_binds_target_before_policy_and_rechecks_before_commit() -> None:
    world, store, memory, registry = await _setup({WRITE: PROJECT})
    tool = registry.get(REMEMBER)
    assert tool
    ctx = await tool.prepare(world.ctx, ARGS)
    assert ctx.memory_target == PROJECT
    with pytest.raises(ToolError, match="permission"):
        await tool.handler(ctx, ARGS)
    assert await world.guard.before(ctx, tool, ARGS) is None
    allowed = replace(ctx, permission_checked=True)
    await tool.handler(allowed, ARGS)
    assert memory.remember.await_args.args[1].scope_id == PROJECT
    await _settings(store, {WRITE: OTHER})
    with pytest.raises(ToolError, match="changed"):
        await tool.handler(allowed, ARGS)
    memory.remember.assert_awaited_once()
    explicit = {**ARGS, "project": PROJECT}
    pinned = await tool.prepare(world.ctx, explicit)
    assert pinned.memory_target is None
    assert await world.guard.before(pinned, tool, explicit) is None
    await tool.handler(replace(pinned, permission_checked=True), explicit)
    assert memory.remember.await_args.args[1].scope_id == PROJECT


@pytest.mark.parametrize("scope", [ROOT, GROUP, FOREIGN, PROJECT + "-other"])
async def test_default_group_personal_or_ungranted_target_cannot_recv_private_material(
    scope: str,
) -> None:
    world, _, memory, registry = await _setup({WRITE: scope})
    tool = registry.get(REMEMBER)
    assert tool
    with pytest.raises(ToolError, match="not writable"):
        await tool.prepare(world.ctx, ARGS)
    memory.remember.assert_not_called()


async def test_implicit_write_never_escalates_a_legacy_acp_read_grant_or_overrides_deny() -> None:
    world, _, memory, registry = await _setup(
        {WRITE: PROJECT}, {"class": "memory.write", "decision": "deny", "scope": PROJECT}
    )
    tool = registry.get(REMEMBER)
    assert tool
    legacy = replace(world.ctx, bot=replace(world.ctx.bot, tools=[RECALL]))
    with pytest.raises(ToolError, match="not writable"):
        await tool.prepare(legacy, ARGS)
    prepared = await tool.prepare(world.ctx, ARGS)
    with pytest.raises(ToolError, match="policy"):
        await world.guard.before(prepared, tool, ARGS)
    memory.remember.assert_not_awaited()


@pytest.mark.parametrize("changed", [False, True])
async def test_approval_for_default_project_is_not_replayed_into_another_project(
    changed: bool,
) -> None:
    world, store, memory, registry = await _setup(
        {WRITE: PROJECT}, {"class": "memory.write", "decision": "ask", "scope": PROJECT}
    )
    tool = registry.get(REMEMBER)
    assert tool
    request: ToolContext = replace(
        world.ctx, invocation={"name": REMEMBER, "arguments": json.dumps(ARGS)}
    )
    pending = await world.guard.before(await tool.prepare(request, ARGS), tool, ARGS)
    assert pending and pending.approval_id
    [item] = await world.access.approvals(USER)
    assert item.review and item.review.action["scope"] == PROJECT
    assert "private note" not in item.review.summary
    await world.access.decide(USER, pending.approval_id, True, False, UUID(int=900), NOW)
    if changed:
        await _settings(store, {WRITE: OTHER})
    saved = await world.guard.resume(world.ctx, pending.approval_id)
    assert (saved is None) == changed
    memory.remember.assert_not_called()


@pytest.mark.parametrize("policy_enabled", [False, True])
async def test_native_dispatch_applies_project_default_only_behind_permission_engine(
    policy_enabled: bool,
) -> None:
    world, _, memory, registry = await _setup({WRITE: PROJECT})
    model = ScriptedModel(
        [
            ModelReply("", (CallRef("save", REMEMBER, json.dumps(ARGS)),), "demo"),
            ModelReply("done", (), "demo"),
        ]
    )
    runtime = AgentRuntime(
        registry=registry,
        model=model,
        tasks=world.tasks,
        service=world.service,
        clock=FakeClock(NOW),
        permissions=world.guard if policy_enabled else None,
    )
    ctx = world.ctx
    handle = RunHandle(USER, ctx.bot, ctx.task, ctx.run)
    events = [event async for event in runtime.execute(handle)]
    assert events[-1].kind == "done"
    if policy_enabled:
        memory.remember.assert_awaited_once()
        assert memory.remember.await_args.args[1].scope_id == PROJECT
    else:
        memory.remember.assert_not_awaited()
