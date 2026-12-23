"""Knowledge web service: routing suggestions, ranking, paths, decisions (L-01)."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.learning.web import Decision, Web, route
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    LearningConflict,
    LearningNotFound,
    Link,
    Membership,
    Node,
    Settings,
    Space,
)

ME, THEM = TenantContext(UUID(int=5801)), TenantContext(UUID(int=5802))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def web() -> Web:
    counter = iter(range(1, 10_000))
    return Web(InMemoryLearningStore(), lambda: UUID(int=0x5800_0000 + next(counter)), lambda: NOW)


async def points(w: Web, *labels: str, known: tuple[str, ...] = ()) -> list[Node]:
    return [
        await w.store.save_node(
            ME, Node(w.new_id(), label, known_state="confirmed" if label in known else "none"), NOW
        )
        for label in labels
    ]


def test_route_follows_the_users_settings() -> None:
    s = Settings(0.85, ("part", "ex", "pre"), 5)
    ai = Link(UUID(int=1), UUID(int=2), UUID(int=3), "part", confidence=0.9, origin="ai")
    assert (route(ai, s).status, route(ai, s).verified) == ("accepted", False)
    assert (
        route(
            Link(UUID(int=1), UUID(int=2), UUID(int=3), "part", confidence=0.8, origin="ai"), s
        ).status
        == "suggested"
    )
    # Thinking types and undecided pairs never skip the learner by default.
    assert (
        route(
            Link(UUID(int=1), UUID(int=2), UUID(int=3), "cause", confidence=0.99, origin="ai"), s
        ).status
        == "suggested"
    )
    assert (
        route(
            Link(
                UUID(int=1),
                UUID(int=2),
                UUID(int=3),
                "undecided",
                confidence=0.99,
                origin="material",
            ),
            s,
        ).status
        == "suggested"
    )
    mine = route(Link(UUID(int=1), UUID(int=2), UUID(int=3), "cause", origin="user"), s)
    assert (mine.status, mine.verified) == ("accepted", True)


async def test_graph_ranks_suggestions_and_counts_unverified() -> None:
    w = web()
    known, a, b, lone, c = await points(
        w, "B+ 树", "索引", "回表", "孤立点", "覆盖索引", known=("B+ 树",)
    )
    await w.connect(ME, Link(w.new_id(), a.id, b.id, "part"))
    await w.suggest(ME, Link(w.new_id(), c.id, b.id, "ex", confidence=0.95, origin="ai"))  # auto
    plain = await w.suggest(ME, Link(w.new_id(), c.id, a.id, "pre", confidence=0.6, origin="ai"))
    valuable = await w.suggest(
        ME, Link(w.new_id(), known.id, lone.id, "cause", confidence=0.6, origin="ai")
    )
    graph = await w.graph(ME)
    assert graph.pending == 2 and graph.unverified == 1
    assert [s.id for s in graph.suggestions] == [valuable.id, plain.id]
    # Within a space only its points and their links show up.
    space = await w.store.save_space(ME, Space(w.new_id(), "MySQL", "interview"), NOW)
    await w.store.set_membership(ME, Membership(space.id, a.id), NOW)
    await w.store.set_membership(ME, Membership(space.id, b.id, state="joined"), NOW)
    inside = await w.graph(ME, space_id=space.id)
    assert {n.id for n in inside.nodes} == {a.id, b.id} and len(inside.links) == 1
    assert {n.id for n in (await w.graph(ME, space_id=space.id, include_todo=False)).nodes} == {
        b.id
    }


async def test_path_uses_accepted_links_both_ways() -> None:
    w = web()
    a, b, c, d = await points(w, "A", "B", "C", "D")
    await w.connect(ME, Link(w.new_id(), a.id, b.id, "pre"))
    await w.connect(ME, Link(w.new_id(), c.id, b.id, "part"))
    await w.suggest(ME, Link(w.new_id(), c.id, d.id, "pre", confidence=0.5, origin="ai"))  # waits
    assert await w.path(ME, a.id, c.id) == [a.id, b.id, c.id]
    assert await w.path(ME, a.id, d.id) is None
    with pytest.raises(LearningNotFound):
        await w.path(THEM, a.id, c.id)


async def test_decide_and_verify() -> None:
    w = web()
    a, b, c = await points(w, "A", "B", "C")
    open_pair = await w.suggest(
        ME, Link(w.new_id(), a.id, b.id, "undecided", confidence=0.3, origin="material")
    )
    other = await w.suggest(ME, Link(w.new_id(), b.id, c.id, "pre", confidence=0.4, origin="ai"))
    results = await w.decide(
        ME,
        [
            Decision(open_pair.id, "accept"),
            Decision(other.id, "ignore"),
            Decision(UUID(int=7), "accept", "pre"),
        ],
    )
    assert results == [(open_pair.id, "needs_type"), (other.id, "ok"), (UUID(int=7), "not_found")]
    assert (await w.decide(ME, [Decision(open_pair.id, "accept", "ana")])) == [(open_pair.id, "ok")]
    accepted = await w.store.get_link(ME, open_pair.id)
    assert (accepted.type, accepted.status, accepted.verified) == ("ana", "accepted", True)
    assert (await w.decide(THEM, [Decision(open_pair.id, "ignore")])) == [
        (open_pair.id, "not_found")
    ]
    auto = await w.suggest(ME, Link(w.new_id(), c.id, a.id, "ex", confidence=0.99, origin="ai"))
    with pytest.raises(LearningConflict):
        await w.verify(ME, auto.id, True, 5)
    await w.verify(ME, auto.id, True, auto.version)
    assert (await w.store.get_link(ME, auto.id)).verified
    wrong = await w.suggest(ME, Link(w.new_id(), b.id, a.id, "part", confidence=0.99, origin="ai"))
    await w.verify(ME, wrong.id, False, wrong.version)
    with pytest.raises(LearningNotFound):
        await w.store.get_link(ME, wrong.id)
