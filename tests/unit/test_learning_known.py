"""L-13 explanations use only unambiguous, confirmed neighbours in the allowed graph."""

import json
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.routes import learning
from mantle.learning.known import explain_from_known
from mantle.runtime.duty_tools import DutyTools
from mantle.runtime.learning_tools import build_learning_tools
from mantle.runtime.tools import ToolContext, ToolError, check_arguments
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import Link, Membership, Node, Space

ME, OTHER = TenantContext(UUID(int=101)), TenantContext(UUID(int=102))
NOW = FakeClock().now()
TOOL = "learning.explain_from_known"


async def test_native_explanation_disambiguates_in_scope_without_disclosing_other_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryLearningStore()
    monkeypatch.setattr(learning, "PostgresLearningStore", lambda _: store)
    suggest, graph, explain = learning.bot_callables(Mock(), FakeClock(), Mock())
    tools = build_learning_tools(suggest=suggest, graph_text=graph, explain_from_known=explain)
    tool = next(t for t in tools if t.name == TOOL)
    assert tool.action_class == "read"
    assert TOOL not in {t.name for t in build_learning_tools(suggest=suggest, graph_text=graph)}
    call = ToolContext(ME, Mock(), Mock(), Mock())

    here = await store.save_space(ME, Space(UUID(int=1), "Math"), NOW)
    empty = await store.save_space(ME, Space(UUID(int=2), "Empty"), NOW)
    foreign = await store.save_space(OTHER, Space(UUID(int=3), "Foreign"), NOW)
    target = Node(UUID(int=10), "Field", "algebra", "A field", aliases=("Corps",))
    namesake = Node(UUID(int=11), "Field", "physics", "Private definition")
    anchor = Node(UUID(int=12), "Ring", known_state="confirmed")
    outside = Node(UUID(int=13), "Private anchor", known_state="confirmed")
    for node in (target, namesake, anchor, outside):
        await store.save_node(ME, node, NOW)
    for node in (target, anchor):
        await store.set_membership(ME, Membership(here.id, node.id), NOW)
    await store.save_link(ME, Link(UUID(int=20), anchor.id, target.id, "pre"), NOW)
    await store.save_link(
        ME, Link(UUID(int=21), target.id, outside.id, "ana", note="Private note"), NOW
    )

    args = {"concept": " field "}
    assert check_arguments(tool.parameters, args) is None
    ambiguous = (await tool.handler(call, args)).content
    assert "同名" in ambiguous and "Private" not in ambiguous and "algebra" not in ambiguous
    # A unique alias still works for existing calls with no space argument.
    assert "Ring" in (await tool.handler(call, {"concept": "corps"})).content
    scoped = {**args, "space_id": str(here.id)}
    assert check_arguments(tool.parameters, scoped) is None
    result = (await tool.handler(call, scoped)).content
    assert "Field（algebra）" in result and "Ring" in result and "Private" not in result
    assert "没有找到" in (await tool.handler(call, {**args, "space_id": str(empty.id)})).content
    assert (
        "没有找到" in (await tool.handler(ToolContext(OTHER, Mock(), Mock(), Mock()), args)).content
    )
    for bad in ("", None, "bad", str(foreign.id), str(UUID(int=99))):
        with pytest.raises(ToolError):
            await tool.handler(call, {**args, "space_id": bad})
    with pytest.raises(ToolError):
        await tool.handler(call, {"concept": " "})

    await store.set_membership(ME, Membership(here.id, namesake.id), NOW)
    assert "同名" in (await tool.handler(call, scoped)).content
    await store.save_node(ME, Node(UUID(int=14), "Doc", aliases=("corps",)), NOW)
    assert "同名" in (await tool.handler(call, {"concept": "Corps"})).content


async def test_known_target_needs_a_confirmed_other_end_and_at_most_five_verified_links() -> None:
    store = InMemoryLearningStore()
    target = Node(UUID(int=1), "Graph", known_state="confirmed")
    await store.save_node(ME, target, NOW)
    for i, (state, status, verified) in enumerate(
        [
            ("none", "accepted", True),
            ("unsure", "accepted", True),
            ("inferred", "accepted", True),
            ("confirmed", "accepted", False),
            ("confirmed", "suggested", True),
            ("confirmed", "ignored", True),
        ]
    ):
        node = Node(UUID(int=10 + i), f"Hidden {i}", known_state=state)
        await store.save_node(ME, node, NOW)
        await store.save_link(
            ME,
            Link(UUID(int=20 + i), target.id, node.id, "part", status=status, verified=verified),
            NOW,
        )
    missing = await explain_from_known(store, ME, None, "Graph")
    assert "补一条联系" in missing and "Hidden" not in missing
    for i in range(6):
        node = Node(UUID(int=30 + i), f"Known {i}", known_state="confirmed")
        await store.save_node(ME, node, NOW)
        src, dst = (target.id, node.id) if i % 2 else (node.id, target.id)
        await store.save_link(ME, Link(UUID(int=40 + i), src, dst, "cause"), NOW)
    text = await explain_from_known(store, ME, None, "Graph")
    assert "Hidden" not in text and "Known 5" not in text and text.count("Known") == 5
    assert "Known 0 —导致→ Graph" in text and "Graph —导致→ Known 1" in text


async def test_undecided_legacy_link_cannot_be_used_even_with_a_verification_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryLearningStore()
    target = await store.save_node(ME, Node(UUID(int=1), "Graph"), NOW)
    anchor = await store.save_node(ME, Node(UUID(int=2), "Edges", known_state="confirmed"), NOW)
    link = Link(UUID(int=3), target.id, anchor.id, "undecided", verified=True)
    monkeypatch.setattr(store, "links", AsyncMock(return_value=[link]))
    text = await explain_from_known(store, ME, None, "Graph")
    assert "补一条联系" in text and "Edges" not in text


async def test_duty_uses_only_its_snapshot_and_never_falls_back_to_a_different_space() -> None:
    space = str(UUID(int=1))
    nodes = [{"id": "target", "label": "Graph", "known_state": "confirmed"}]
    links = []
    for i in range(8):
        nodes.append({"id": str(i), "label": f"Known {i}", "known_state": "confirmed"})
        links.append({"id": str(i), "src": str(i), "dst": "target", "verified": True})
    links[0]["status"] = "ignored"
    links[1]["type"] = "undecided"
    snapshot = {"space_id": space, "nodes": nodes, "links": links}
    tools = DutyTools(ME, Mock(), snapshot, (TOOL,), Mock(), inspect_visual=AsyncMock())
    name = "mantle." + TOOL
    args = {"concept": "graph"}
    old = await tools.call(name, args)
    assert old == await tools.call(name, {**args, "space_id": space})
    assert [row["link"]["id"] for row in json.loads(old)] == ["2", "3", "4", "5", "6"]
    for bad in ("", "bad", str(UUID(int=2))):
        with pytest.raises(ToolError):
            await tools.call(name, {**args, "space_id": bad})
    nodes.append({"id": "duplicate", "label": "GRAPH", "known_state": "none"})
    assert await tools.call(name, args) == "[]"
    disabled = DutyTools(ME, Mock(), snapshot, (), Mock(), inspect_visual=AsyncMock())
    with pytest.raises(ToolError):
        await disabled.call(name, args)
