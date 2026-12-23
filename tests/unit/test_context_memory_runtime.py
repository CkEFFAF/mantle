"""Memory access is checked on compilation, explicit recall and every retry."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.context.protocol import KnowledgeBoundary
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.core.fakes import FakeClock
from mantle.gateway.context_compilation import ContextCompilation
from mantle.gateway.context_recall import ContextRecall
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.tools import ToolError
from mantle.substrate.context_protocol import SENSITIVE_NOTICE, ContextSource
from mantle.substrate.memory_grants_fakes import FakeMemoryGrantStore
from tests.unit.test_duty_runner import ME
from tests.unit.test_duty_runner import duty as duty
from tests.unit.test_research_tools import BOT, NOW, PROJECT, ROOT, USER
from tests.unit.test_workspace_memory import OTHER, READ, _piece, _setup

PRIVATE = UUID(int=88342)
PIN = UUID(int=88343)


async def test_compiler_merges_visible_approvals_without_leaking_hidden_sources() -> None:
    source = AsyncMock(spec=ContextSource)
    source.candidates.return_value = ()
    source.sensitive.return_value = (
        (PRIVATE, PROJECT),
        (PIN, ROOT),
        (PRIVATE, PROJECT),
        (UUID(int=889), OTHER),
    )
    world, store, memory, _ = await _setup({READ: [PROJECT]})
    bot = world.ctx.bot
    run = world.ctx.run.id
    refs = AsyncMock()
    ref = SimpleNamespace(
        kind="memory",
        scope_id=PROJECT,
        target_id=str(PIN),
        id=UUID(int=88344),
        snapshot={"title": "hidden marker"},
    )
    refs.pins.side_effect = lambda ctx, scope: (
        [SimpleNamespace(ref=ref)] if scope == PROJECT else []
    )
    memory.get.return_value = None
    grants = FakeMemoryGrantStore()
    grants.live.add((USER.user_id, BOT, run))
    for key, _ in source.sensitive.return_value:
        grants.eligible[USER.user_id, key, BOT] = 1
    service = ContextCompilation(
        source=source,
        conversations=AsyncMock(),
        memory=memory,
        refs=refs,
        records=AsyncMock(),
        scopes=AsyncMock(),
        clock=FakeClock(NOW),
        workspaces=store,
        grants=grants,
    )

    async def prepare(active=bot, run_id=None):
        request = await service.prepare(
            USER,
            active,
            query="test",
            instructions="answer",
            window_tokens=4096,
            output_tokens=256,
            scope_id=PROJECT,
            run_id=run_id,
        )
        return ContextCompiler(TokenEstimator()).compile(request)

    preview = await prepare()
    assert not grants.requested and not preview.included
    assert [m.text for m in preview.messages].count(SENSITIVE_NOTICE) == 1
    assert not any(
        str(PRIVATE) in m.text or str(PIN) in m.text or "hidden marker" in m.text
        for m in preview.messages
    )
    forbidden = replace(bot, permission_mode={"preset": "ask_every_time"})
    assert not any(m.text == SENSITIVE_NOTICE for m in (await prepare(forbidden, run)).messages)
    assert not grants.requested
    for _ in range(2):
        assert (await prepare(bot, run)) == preview
    assert grants.requested == {(USER.user_id, run)}
    assert {row.memory_id for row in await grants.grants(USER, NOW)} == {PRIVATE, PIN}
    assert source.sensitive.await_args.kwargs == {"profiles": True}
    assert source.sensitive.await_args.args[2] == (PIN,)
    assert source.candidates.await_args.args[1].automatic
    assert source.candidates.await_args.args[1].run_id == run
    assert source.candidates.await_args.args[1].bot_id == BOT
    assert memory.list_items.await_args.kwargs["bot_id"] == BOT
    assert memory.list_items.await_args.kwargs["run_id"] == run
    assert memory.get.await_args.kwargs == {"bot_id": BOT, "run_id": run}


async def test_explicit_recall_revalidates_run_grant_and_revocation() -> None:
    source = AsyncMock(spec=ContextSource)
    world, _, _, _ = await _setup({})
    call = world.ctx
    run = call.run.id
    piece = _piece(1, PROJECT)
    grants = FakeMemoryGrantStore()
    grants.live.add((USER.user_id, BOT, run))
    grants.eligible[USER.user_id, piece.id, BOT] = 1
    recall = ContextRecall(source, world.bots, FakeClock(NOW), grants=grants)
    source.sensitive.return_value = ((piece.id, PROJECT),)
    source.candidates.return_value = ()
    denied = await recall(call, {"query": "memory"})
    assert denied.content == SENSITIVE_NOTICE and denied.references == ()
    assert len(await grants.grants(USER, NOW)) == 1
    await grants.decide(USER, piece.id, BOT, "once", NOW, run_id=run)
    source.sensitive.return_value = ()
    source.candidates.return_value = (piece,)
    allowed = await recall(call, {"query": "memory"})
    assert piece.text in allowed.content and allowed.recall
    query = source.candidates.await_args.args[1]
    assert query.run_id == run and query.bot_id == BOT and not query.automatic
    source.visible_pieces.return_value = (replace(piece, text_rank=None),)
    assert await recall.legacy_visible(call, allowed.recall)
    assert not await recall.legacy_visible(call, replace(allowed.recall, run_id=UUID(int=995)))
    await grants.decide(USER, piece.id, BOT, "revoke", NOW)
    source.visible_pieces.return_value = ()
    assert not await recall.legacy_visible(call, allowed.recall)
    b = KnowledgeBoundary(USER.user_id, call.bot.scope_id, tuple(call.bot.projects))
    assert not (await recall.refresh(USER, b, allowed.recall)).pieces
    assert source.visible_pieces.await_args.kwargs == {
        "bot_id": BOT,
        "run_id": run,
        "include_archived": False,
    }


async def test_open_ref_never_replays_stale_memory_snapshots() -> None:
    world, _, memory, _ = await _setup({})
    refs = AsyncMock()
    refs.get.return_value = SimpleNamespace(
        id=PIN,
        scope_id=PROJECT,
        kind="memory",
        target_id=str(PRIVATE),
        snapshot={"title": "stale summary"},
    )
    tools = {
        t.name: t
        for t in build_core_tools(
            memory=memory,
            records=AsyncMock(),
            refs=refs,
            tasks=world.tasks,
            clock=FakeClock(NOW),
            ids=lambda: UUID(int=101),
        )
    }
    call = world.ctx
    tool = tools["refs.open"]
    memory.get.return_value = SimpleNamespace(status="active", valid_until=None, scope_id=PROJECT)
    link = await tool.handler(call, {"id": str(PIN)})
    assert "stale summary" not in link.content and str(PRIVATE) in link.content
    memory.get.return_value = None
    with pytest.raises(ToolError, match="No such reference"):
        await tool.handler(call, {"id": str(PIN)})
    assert memory.get.await_args.kwargs == {"bot_id": BOT, "run_id": call.run.id}
    with pytest.raises(ToolError, match="Knowledge"):
        await tools["memory.remember"].handler(call, {"kind": "knowledge", "content": "override"})


async def test_duty_feedback_reloads_access_between_attempts(duty) -> None:
    runner, bot, pending, plan, model, _ = duty
    feedback = SimpleNamespace(
        content="feedback_marker",
        authority_bot_id=bot.id,
        scope_id=bot.scope_id,
        provenance={"duty": pending.duty, "source": "duty_feedback"},
        valid_until=None,
    )
    runner.memory.list_items.side_effect = [[feedback], []]
    model.outputs = ["{}", '{"value":"ok"}']
    assert (await runner.execute(ME, pending, plan)).status == "done"
    assert "feedback_marker" in model.calls[0].messages[-1].content
    assert "feedback_marker" not in model.calls[1].messages[-1].content
    assert all(
        c.kwargs["bot_id"] == bot.id and not c.kwargs.get("run_id")
        for c in runner.memory.list_items.await_args_list
    )
