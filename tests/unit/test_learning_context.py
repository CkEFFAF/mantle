"""Only permitted personal learning chats can preload confirmed graph connections."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.core.fakes import FakeClock
from mantle.gateway.context_compilation import ContextCompilation
from mantle.substrate.conversations_protocol import Conversation
from mantle.substrate.learning_protocol import KnownRelation, LearningStore
from tests.unit.test_learning_inquiry import COACH, ME, NOW, setup_inquiry
from tests.unit.test_workspace_runtime import _change, _store

HUB = f"user:{ME.user_id}/domain:learning/project:hub"
ROOM = Conversation(UUID(int=1), "project", HUB, None, [COACH], [], None, None, 1, NOW, NOW)


async def _setup():
    service = await setup_inquiry()
    coach = await service.bots.get(ME, COACH)
    assert coach is not None
    store = await _store(ME, COACH, "learning")
    store.agent_scopes[ME.user_id, COACH] = coach.scope_id
    memory, conversations, refs, source = (AsyncMock() for _ in range(4))
    source.candidates.return_value = ()
    source.earlier.return_value = ()
    memory.list_items.return_value = []
    conversations.messages.return_value = []
    refs.pins.return_value = []
    learning = AsyncMock(spec=LearningStore)
    learning.known_relations.return_value = [
        KnownRelation(UUID(int=32), "点积", "注意力", "pre", "注意力")
    ]
    scopes = AsyncMock()
    scopes.get.return_value = SimpleNamespace(status="active")
    service = ContextCompilation(
        source=source,
        conversations=conversations,
        memory=memory,
        refs=refs,
        records=AsyncMock(),
        scopes=scopes,
        workspaces=store,
        learning=learning,
        clock=FakeClock(NOW),
    )

    async def prepare(
        bot=coach, chat=ROOM, *, trust="trusted", include=True, query="注意力的原理？"
    ):
        return await service.prepare(
            ME,
            bot,
            query=query,
            query_trust=trust,
            include_learning=include,
            instructions="help",
            window_tokens=4096,
            output_tokens=256,
            conversation=chat,
        )

    return prepare, coach, learning, store, scopes


async def test_known_links_fit_the_recall_budget_as_untrusted_material():
    prepare, coach, graph, store, scopes = await _setup()
    compiled = await prepare()
    assert len(compiled.candidates) == 1
    item = compiled.candidates[0]
    assert item.scope_id == HUB and item.kind == "plugin"
    assert item.trust == "untrusted" and item.tier == "tentative"
    assert item.text == "点积 —先学→ 注意力"
    result = ContextCompiler(TokenEstimator()).compile(compiled)
    assert result.tainted_by == (f"learning.known:{item.id}",)
    assert any("<external " in m.text and item.text in m.text for m in result.messages)
    direct = replace(ROOM, kind="direct", scope_id=coach.scope_id)
    assert (await prepare(chat=direct)).candidates == compiled.candidates
    scopes.get.return_value.status = "archived"
    assert not (await prepare()).candidates
    scopes.get.return_value.status = "active"
    await _change(store, ME, "learning")
    assert not (await prepare()).candidates
    assert graph.known_relations.await_count == 2


async def test_no_automatic_read_without_a_trusted_chat_and_current_authority():
    prepare, bot, graph, store, _ = await _setup()
    for chat in (
        None,
        replace(ROOM, bot_ids=[]),
        replace(ROOM, archived_at=NOW),
        replace(ROOM, kind="group"),
        replace(ROOM, scope_id=HUB + "-other"),
        replace(ROOM, kind="direct", scope_id=bot.scope_id, bot_ids=[COACH, UUID(int=10)]),
    ):
        assert not (await prepare(chat=chat)).candidates
    for changed in (
        replace(bot, slug="other"),
        replace(bot, projects=[]),
        replace(bot, status="paused"),
        replace(bot, scope_id="user:invalid"),
        replace(bot, permission_mode={"preset": "ask_every_time"}),
        replace(bot, permission_mode={"rules": [{"action_class": "read", "decision": "deny"}]}),
    ):
        assert not (await prepare(changed)).candidates
    assert not (await prepare(include=False)).candidates
    assert not (await prepare(trust="untrusted")).candidates
    assert not (await prepare(trust="internal")).candidates
    assert not (await prepare(query=" ")).candidates
    row = next(r for r in await store.list_workspaces(ME) if r.key == "learning")
    await store.update(ME, replace(row, settings={"memory.read_scopes": []}), NOW)
    assert not (await prepare()).candidates
    graph.known_relations.assert_not_awaited()


@pytest.mark.parametrize("name", ["AI", "ai", "Ai"])
async def test_ignore_substrings_duplicates_and_sensitive_terms_before_limiting(name):
    prepare, _, graph, _, _ = await _setup()
    first = KnownRelation(UUID(int=41), "<sample>", "AI", "ana", name)
    graph.known_relations.return_value = [
        replace(first, id=UUID(int=42), matched="train", dst="Other"),
        replace(first, id=UUID(int=43), src="病历"),
        replace(first, id=UUID(int=44), dst="银行卡"),
        replace(first, id=UUID(int=45), type="undecided"),
        replace(first, id=UUID(int=46), matched="私人电话"),
        first,
        first,
        *(replace(first, id=UUID(int=i), src=f"Topic {i}") for i in range(60, 70)),
    ]
    request = await prepare(query="解释 AI、training、私人电话")
    assert [p.id.int for p in request.candidates] == [41, 60, 61, 62, 63]
    result = ContextCompiler(TokenEstimator()).compile(request)
    assert any("&lt;sample&gt;" in m.text for m in result.messages)
    assert all("<sample>" not in m.text for m in result.messages)
    assert not (await prepare(query="explaining a trainer")).candidates


async def test_chat_tool_requires_live_workspace_and_exact_target():
    from mantle.gateway.learning_context import scoped_explanation
    from mantle.runtime.learning_tools import build_learning_tools
    from mantle.runtime.tools import ToolContext

    _, coach, graph, store, scopes = await _setup()
    chats = AsyncMock()
    chats.get.return_value = ROOM
    explain = scoped_explanation(graph, store, scopes, chats, FakeClock(NOW))
    tools = build_learning_tools(
        suggest=AsyncMock(), graph_text=AsyncMock(), scoped_explain=explain
    )
    tool = next(t for t in tools if t.name == "learning.explain_from_known")
    run = UUID(int=80)
    space = UUID(int=9)
    call = ToolContext(
        ME,
        coach,
        SimpleNamespace(conversation_id=ROOM.id, scope_id=HUB),
        SimpleNamespace(id=run),
        "trusted",
    )
    args = {"concept": "注意力", "space_id": str(space)}
    result = await tool.handler(call, args)
    assert result.content == "点积 —先学→ 注意力" and result.trust == "untrusted"
    graph.known_relations.assert_awaited_once_with(
        ME, "注意力", bot_id=coach.id, run_id=run, space_id=space
    )
    assert "点积" not in (await tool.handler(call, {**args, "concept": "注意力层"})).content
    await _change(store, ME, "learning")
    assert "点积" not in (await tool.handler(call, args)).content
