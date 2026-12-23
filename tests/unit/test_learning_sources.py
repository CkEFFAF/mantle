"""Extraction lands as points and routed links; removing a source withdraws what it brought (L-02)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.learning.sources import ProposedLink, ProposedNode, Sources, extraction_brief
from mantle.learning.web import Web
from mantle.runtime.learning_tools import build_learning_tools
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Link,
    Node,
    Space,
)

ME, THEM = TenantContext(UUID(int=5901)), TenantContext(UUID(int=5902))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def service() -> Sources:
    counter = iter(range(1, 10_000))
    return Sources(
        InMemoryLearningStore(), lambda: UUID(int=0x5900_0000 + next(counter)), lambda: NOW
    )


async def test_apply_matches_creates_and_routes() -> None:
    s = service()
    space = await s.store.save_space(ME, Space(UUID(int=1), "MySQL", "interview"), NOW)
    known = await s.store.save_node(
        ME, Node(UUID(int=2), "B+ 树", aliases=("B+tree",), known_state="confirmed"), NOW
    )
    source = await s.add(
        ME, "索引笔记", "InnoDB 的索引是 B+ 树。回表要先查二级索引。", space_id=space.id
    )
    with pytest.raises(LearningConflict):
        await s.add(ME, "重复", "InnoDB 的索引是 B+ 树。  回表要先查二级索引。")
    done = await s.apply(
        ME,
        source.id,
        None,
        [
            ProposedNode("索引", gist="加速查找的数据结构"),
            ProposedNode("B+tree"),
            ProposedNode("回表"),
        ],
        [
            ProposedLink(
                "B+ 树", "索引", "part", 0.95, "索引用 B+ 树实现", "InnoDB 的索引是 B+ 树"
            ),
            ProposedLink("回表", "索引", "cause", 0.99, "因为二级索引不含整行"),
            ProposedLink("索引", "没有的点", "ex", 0.9),
        ],
    )
    assert (done.new_nodes, done.matched_nodes, done.accepted, done.suggested) == (2, 1, 1, 1)
    assert len(done.skipped) == 1
    links = await s.store.links(ME, statuses=("accepted", "suggested"))
    auto = next(link for link in links if link.type == "part")
    assert (
        not auto.verified
        and auto.evidence[0].quote == "InnoDB 的索引是 B+ 树"
        and auto.evidence[0].source_id == source.id
    )
    members = await s.store.memberships(ME, space.id)
    assert len(members) == 2 and all(m.state == "todo" for m in members)
    stored = await s.store.get_source(ME, source.id)
    assert len(stored.added_nodes) == 2 and len(stored.added_links) == 2
    _ = known


async def test_untrusted_runs_never_auto_accept() -> None:
    s = service()
    await s.store.save_node(ME, Node(UUID(int=3), "A"), NOW)
    await s.store.save_node(ME, Node(UUID(int=4), "B"), NOW)
    done = await s.apply(
        ME, None, None, [], [ProposedLink("A", "B", "part", 0.99)], origin="ai", allow_auto=False
    )
    assert (done.accepted, done.suggested) == (0, 1)


async def test_remove_withdraws_only_what_the_user_has_not_kept() -> None:
    s = service()
    source = await s.add(ME, "资料", "甲乙丙丁")
    await s.apply(
        ME,
        source.id,
        None,
        [ProposedNode("甲"), ProposedNode("乙"), ProposedNode("丙"), ProposedNode("丁")],
        [ProposedLink("甲", "乙", "part", 0.99), ProposedLink("丙", "丁", "pre", 0.5)],
    )
    web = Web(s.store, lambda: UUID(int=99), lambda: NOW)
    # The user draws their own link from 丙, and confirms nothing else.
    nodes = {n.label: n for n in await s.store.nodes(ME)}
    await web.connect(ME, Link(UUID(int=98), nodes["丙"].id, nodes["乙"].id, "ana"))
    withdrawn = await s.remove(ME, source.id)
    assert withdrawn == (2, 2)  # the unconfirmed auto link and the suggestion; 甲 and 丁 go
    left = {n.label for n in await s.store.nodes(ME)}
    assert left == {"乙", "丙"}
    assert [link.type for link in await s.store.links(ME)] == ["ana"]
    with pytest.raises(LearningNotFound):
        await s.remove(ME, source.id)


async def test_limits_and_other_accounts() -> None:
    s = service()
    with pytest.raises(InvalidLearning):
        await s.apply(ME, None, None, [ProposedNode(f"点{i}") for i in range(41)], [])
    source = await s.add(ME, "资料", "内容")
    with pytest.raises(LearningNotFound):
        await s.apply(THEM, source.id, None, [ProposedNode("偷")], [])
    with pytest.raises(LearningNotFound):
        await s.remove(THEM, source.id)
    brief = extraction_brief(source, ["已有点"], "MySQL")
    assert str(source.id) in brief and "已有点" in brief and "learning.suggest" in brief


async def test_tools_pass_trust_and_map_errors() -> None:
    seen: list[str] = []

    async def suggest(
        ctx: TenantContext,
        source: UUID | None,
        space: UUID | None,
        nodes: list[Any],
        links: list[Any],
        trust: str,
    ) -> str:
        seen.append(trust)
        if nodes and nodes[0].get("label") == "bad":
            raise InvalidLearning("nodes")
        return "ok"

    async def graph_text(ctx: TenantContext, space: UUID | None, query: str | None) -> str:
        raise LearningNotFound

    tools = {t.name: t for t in build_learning_tools(suggest=suggest, graph_text=graph_text)}
    assert (
        tools["learning.suggest"].action_class == "record.write"
        and tools["learning.graph"].action_class == "read"
    )
    bot = SimpleNamespace(id=UUID(int=8), name="学习教练", scope_id="x", projects=[])
    call = ToolContext(
        ME,
        cast(Any, bot),
        cast(Any, SimpleNamespace(conversation_id=None)),
        cast(Any, None),
        trust="untrusted",
    )
    assert (
        await tools["learning.suggest"].handler(call, {"nodes": [{"label": "x"}]})
    ).content == "ok"
    assert seen == ["untrusted"]
    with pytest.raises(ToolError):
        await tools["learning.suggest"].handler(call, {"nodes": [{"label": "bad"}]})
    with pytest.raises(ToolError):
        await tools["learning.graph"].handler(call, {"space_id": str(UUID(int=1))})
