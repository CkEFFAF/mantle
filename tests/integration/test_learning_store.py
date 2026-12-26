"""Knowledge web store contract: fake and PostgreSQL (0057)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    Evidence,
    InvalidLearning,
    KnownRelation,
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Link,
    Membership,
    Node,
    Settings,
    Space,
    SpaceInUse,
)

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 57_000 + n)


@pytest.fixture
async def learning_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.learn_sources WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_links WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_memberships WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_nodes WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_spaces WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.learn_settings WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> LearningStore:
    if request.param == "postgres":
        return PostgresLearningStore(request.getfixturevalue("learning_db"))
    return InMemoryLearningStore()


async def test_spaces_nodes_memberships_and_isolation(store: LearningStore) -> None:
    space = await store.save_space(ME, Space(uid(1), "MySQL 面试", "interview"), NOW)
    tx = await store.save_node(
        ME, Node(uid(2), "事务", gist="一组要么全成要么全败的操作", aliases=("transaction",)), NOW
    )
    mvcc = await store.save_node(ME, Node(uid(3), "MVCC", known_state="confirmed"), NOW)
    with pytest.raises(LearningConflict):
        await store.save_node(ME, Node(uid(4), "事务"), NOW)  # same label, same sense
    other = await store.save_node(ME, Node(uid(5), "事务", sense="文书里的事务"), NOW)
    assert other.sense == "文书里的事务"
    await store.set_membership(ME, Membership(space.id, tx.id, "trunk", "joined"), NOW)
    await store.set_membership(ME, Membership(space.id, mvcc.id), NOW)
    members = await store.memberships(ME, space.id)
    assert {(m.node_id, m.role, m.state) for m in members} == {
        (tx.id, "trunk", "joined"),
        (mvcc.id, "detail", "todo"),
    }
    assert [n.id for n in await store.nodes(ME, text="transac")] == [tx.id]
    renamed = await store.save_space(ME, replace(space, title="数据库面试"), NOW, expected=1)
    assert renamed.version == 2
    with pytest.raises(LearningConflict):
        await store.save_space(ME, space, NOW, expected=1)
    # Another account sees nothing and cannot touch anything.
    assert await store.spaces(THEM) == [] and await store.nodes(THEM) == []
    assert await store.memberships(THEM) == []
    for attempt in (
        store.save_space(THEM, replace(space, title="x"), NOW, expected=2),
        store.delete_space(THEM, space.id),
        store.save_node(THEM, replace(tx, label="x"), NOW, expected=1),
        store.delete_node(THEM, tx.id),
        store.remove_membership(THEM, space.id, tx.id),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    with pytest.raises(LearningNotFound):
        await store.set_membership(THEM, Membership(space.id, tx.id), NOW)
    with pytest.raises(InvalidLearning):
        await store.save_node(ME, Node(uid(6), " "), NOW)
    # Deleting a space keeps the points.
    await store.delete_space(ME, space.id)
    assert len(await store.nodes(ME)) == 3 and await store.memberships(ME) == []


async def test_only_an_empty_space_goes_when_that_is_asked(store: LearningStore) -> None:
    space = await store.save_space(ME, Space(uid(400), "空的"), NOW)
    node = await store.save_node(ME, Node(uid(401), "点"), NOW)
    await store.set_membership(ME, Membership(space.id, node.id), NOW)
    with pytest.raises(SpaceInUse):
        await store.delete_space(ME, space.id, only_empty=True)
    await store.remove_membership(ME, space.id, node.id)
    with pytest.raises(LearningNotFound):
        await store.delete_space(THEM, space.id, only_empty=True)
    await store.delete_space(ME, space.id, only_empty=True)
    assert await store.spaces(ME) == []


async def test_links_statuses_uniqueness_and_cascade(store: LearningStore) -> None:
    a = await store.save_node(ME, Node(uid(10), "索引"), NOW)
    b = await store.save_node(ME, Node(uid(11), "B+ 树"), NOW)
    c = await store.save_node(ME, Node(uid(12), "页分裂"), NOW)
    made = await store.save_link(
        ME,
        Link(
            uid(13),
            b.id,
            a.id,
            "part",
            reason="索引用 B+ 树实现",
            confidence=0.9,
            origin="ai",
            status="accepted",
            verified=False,
            evidence=(Evidence("InnoDB 索引是 B+ 树"),),
        ),
        NOW,
    )
    assert made.evidence[0].quote == "InnoDB 索引是 B+ 树" and not made.verified
    with pytest.raises(LearningConflict):
        await store.save_link(ME, Link(uid(14), b.id, a.id, "part"), NOW)
    guess = await store.save_link(
        ME,
        Link(
            uid(15),
            c.id,
            b.id,
            "undecided",
            confidence=0.4,
            origin="ai",
            status="suggested",
            verified=False,
        ),
        NOW,
    )
    with pytest.raises(InvalidLearning):
        await store.save_link(ME, replace(guess, status="accepted"), NOW, expected=1)
    assert [x.id for x in await store.links(ME)] == [made.id]
    assert [x.id for x in await store.links(ME, statuses=("suggested",))] == [guess.id]
    assert [
        x.id for x in await store.links(ME, statuses=("accepted", "suggested"), node_ids=(c.id,))
    ] == [guess.id]
    with pytest.raises(InvalidLearning):
        await store.save_link(ME, Link(uid(16), a.id, a.id, "ex"), NOW)
    # Ignored links free the pair for a new decision.
    await store.save_link(ME, replace(guess, type="cause", status="ignored"), NOW, expected=1)
    await store.save_link(ME, Link(uid(17), c.id, b.id, "cause"), NOW)
    # Another account: invisible, and cannot link its own points to mine.
    assert await store.links(THEM, statuses=("accepted", "suggested", "ignored")) == []
    theirs = await store.save_node(THEM, Node(uid(18), "别人的点"), NOW)
    for attempt in (
        store.get_link(THEM, made.id),
        store.delete_link(THEM, made.id),
        store.save_link(THEM, Link(uid(19), theirs.id, a.id, "ex"), NOW),
        store.save_link(THEM, replace(made, note="x"), NOW, expected=1),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    # Deleting a point removes its links.
    await store.delete_node(ME, b.id)
    assert await store.links(ME, statuses=("accepted", "suggested", "ignored")) == []


async def test_known_relations_are_minimal_tenant_scoped_and_unambiguous(
    store: LearningStore,
) -> None:
    space = await store.save_space(ME, Space(uid(1), "Math"), NOW)
    target = Node(
        uid(2), "Field", "Private sense", "Private gist", ("  Algebra  ", "ALGEBRA", "a_%")
    )
    anchor = Node(uid(3), "Ring", known_state="confirmed")
    for node in (target, anchor):
        await store.save_node(ME, node, NOW)
        await store.set_membership(ME, Membership(space.id, node.id, state="joined"), NOW)
    link = Link(
        uid(4),
        anchor.id,
        target.id,
        "pre",
        note="Private note",
        reason="Private reason",
        evidence=(Evidence("Private evidence"),),
    )
    await store.save_link(ME, link, NOW)
    expected = KnownRelation(link.id, "Ring", "Field", "pre", "Algebra")
    query = "Examples of FIELD in algebra?"
    assert await store.known_relations(ME, query) == [expected]
    assert await store.known_relations(ME, "Private") == []
    assert await store.known_relations(ME, "aXY") == []
    assert await store.known_relations(ME, "a_%") == [replace(expected, matched="a_%")]
    assert await store.known_relations(ME, "Ring") == []  # the other end is not confirmed
    assert await store.known_relations(ME, " ") == []
    assert await store.known_relations(ME, "Field\x00") == []
    assert await store.known_relations(THEM, query) == []

    # Colliding tenant-local ids must not supply a peer, steal a hit or create ambiguity.
    await store.save_space(THEM, space, NOW)
    for node in (target, replace(anchor, label="Foreign")):
        await store.save_node(THEM, node, NOW)
        await store.set_membership(THEM, Membership(space.id, node.id, state="joined"), NOW)
    await store.save_link(THEM, link, NOW)
    assert await store.known_relations(THEM, query) == [replace(expected, src="Foreign")]
    assert await store.known_relations(ME, query) == [expected]

    # A second sense need not be joined to make a term ambiguous. A uniquely
    # matched alias is still usable until another point also claims it.
    await store.save_node(ME, Node(uid(5), "field", "Physics"), NOW)
    assert await store.known_relations(ME, "FIELD") == []
    assert await store.known_relations(ME, query) == [expected]
    await store.save_node(ME, Node(uid(6), "Another", aliases=("algebra",)), NOW)
    assert await store.known_relations(ME, query) == []
    assert await store.known_relations(THEM, query) == [replace(expected, src="Foreign")]


async def test_known_relations_need_a_joined_shared_space_and_verified_link(
    store: LearningStore,
) -> None:
    here = await store.save_space(ME, Space(uid(1), "Here"), NOW)
    there = await store.save_space(ME, Space(uid(2), "There"), NOW)
    target = await store.save_node(ME, Node(uid(3), "Graph", known_state="confirmed"), NOW)
    anchor = await store.save_node(ME, Node(uid(4), "Edge", known_state="confirmed"), NOW)
    await store.set_membership(ME, Membership(here.id, target.id, state="joined"), NOW)
    await store.set_membership(ME, Membership(there.id, target.id), NOW)
    await store.set_membership(ME, Membership(there.id, anchor.id), NOW)
    link = await store.save_link(ME, Link(uid(5), target.id, anchor.id, "part"), NOW)
    query = "Graph edge"
    assert await store.known_relations(ME, query) == []
    await store.set_membership(ME, Membership(here.id, anchor.id), NOW)
    forward = KnownRelation(link.id, "Graph", "Edge", "part", "Graph")
    assert await store.known_relations(ME, query) == [forward]
    for node in (target, anchor):
        await store.set_membership(ME, Membership(there.id, node.id, state="joined"), NOW)
    # Both ends can match. Shared spaces do not multiply the number of hits.
    assert await store.known_relations(ME, query) == [forward, replace(forward, matched="Edge")]
    await store.save_node(ME, replace(anchor, known_state="inferred"), NOW, expected=1)
    assert await store.known_relations(ME, "Graph") == []
    await store.save_node(ME, anchor, NOW, expected=2)
    for status, verified in (("accepted", False), ("suggested", True), ("ignored", True)):
        link = await store.save_link(
            ME, replace(link, status=status, verified=verified), NOW, expected=link.version
        )
        assert await store.known_relations(ME, query) == []
    await store.save_link(
        ME, replace(link, status="accepted", verified=True), NOW, expected=link.version
    )
    await store.delete_space(ME, there.id)
    assert await store.known_relations(ME, query) == [forward]
    await store.remove_membership(ME, here.id, target.id)
    assert await store.known_relations(ME, query) == []


async def test_known_relations_bound_sorted_candidates_after_matching(store: LearningStore) -> None:
    space = await store.save_space(ME, Space(uid(1), "Math"), NOW)
    short = await store.save_node(ME, Node(uid(2), "Tree"), NOW)
    long = await store.save_node(ME, Node(uid(3), "Binary tree"), NOW)
    for target in (short, long):
        await store.set_membership(ME, Membership(space.id, target.id, state="joined"), NOW)
    for i in reversed(range(9)):
        peer = await store.save_node(
            ME, Node(uid(10 + i), f"Anchor {i}", known_state="confirmed"), NOW
        )
        await store.set_membership(ME, Membership(space.id, peer.id), NOW)
        if i == 0:
            await store.save_link(ME, Link(uid(999), long.id, peer.id, "part"), NOW)
        for j, kind in enumerate(("pre", "cause", "part", "ana", "con", "ex")):
            await store.save_link(ME, Link(uid(100 + 6 * i + j), short.id, peer.id, kind), NOW)
    rows = await store.known_relations(ME, "binary TREE")
    assert [r.id for r in rows] == [uid(999), *(uid(i) for i in range(100, 149))]


async def test_settings(store: LearningStore) -> None:
    assert (await store.settings(ME)).version == 0
    saved = await store.save_settings(ME, Settings(0.9, ("part",), 4, False), NOW, expected=0)
    assert saved.version == 1 and saved.auto_threshold == pytest.approx(0.9)
    with pytest.raises(LearningConflict):
        await store.save_settings(ME, Settings(), NOW, expected=0)
    with pytest.raises(InvalidLearning):
        await store.save_settings(ME, Settings(0.5), NOW, expected=1)
    assert (await store.settings(THEM)).version == 0


async def test_concurrent_node_updates_have_one_winner(store: LearningStore) -> None:
    node = await store.save_node(ME, Node(uid(30), "并发"), NOW)
    outcomes = await asyncio.gather(
        *(store.save_node(ME, replace(node, gist=f"第{i}版"), NOW, expected=1) for i in range(5)),
        return_exceptions=True,
    )
    assert sum(1 for o in outcomes if isinstance(o, Node)) == 1
    assert all(isinstance(o, (Node, LearningConflict)) for o in outcomes)


async def test_sources_dedupe_additions_and_isolation(store: LearningStore) -> None:
    from mantle.substrate.learning_protocol import Source

    space = await store.save_space(ME, Space(uid(40), "索引", "interview"), NOW)
    sha = "a" * 64
    made = await store.add_source(
        ME, Source(uid(41), "InnoDB 索引笔记", "paste", "B+ 树……", sha, space.id), NOW
    )
    assert made.status == "ready" and made.space_id == space.id
    with pytest.raises(LearningConflict):
        await store.add_source(ME, Source(uid(42), "同一份", "paste", "B+ 树……", sha), NOW)
    listed = await store.sources(ME)
    assert [s.id for s in listed] == [made.id] and listed[0].text == ""  # lists carry no text
    assert (await store.get_source(ME, made.id)).text == "B+ 树……"
    added = await store.record_additions(ME, made.id, (uid(43),), (uid(44), uid(45)), NOW)
    again = await store.record_additions(ME, made.id, (uid(43),), (uid(45),), NOW)
    assert set(added.added_links) == {uid(44), uid(45)} and set(again.added_nodes) == {uid(43)}
    assert await store.sources(THEM) == []
    for attempt in (
        store.get_source(THEM, made.id),
        store.record_additions(THEM, made.id, (), (), NOW),
        store.mark_source(THEM, made.id, "removed", NOW),
        store.add_source(THEM, Source(uid(46), "x", "paste", "y", "b" * 64, space.id), NOW),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    await store.mark_source(ME, made.id, "removed", NOW)
    assert await store.sources(ME) == []
    with pytest.raises(LearningNotFound):
        await store.get_source(ME, made.id)
    page = Source(uid(48), "WAL", "web", "abc", "c" * 64, url="https://sqlite.org/wal.html")
    assert (await store.add_source(ME, page, NOW)).url == page.url
    assert (await store.sources(ME))[0].url == page.url
    for bad in (
        Source(uid(49), "WAL", "web", "abc", "d" * 64),
        Source(uid(49), "WAL", "web", "abc", "d" * 64, url="javascript:alert(1)"),
        Source(uid(49), "WAL", "web", "abc", "d" * 64, url="https://me:pw@example.com/"),
        Source(uid(49), "WAL", "paste", "abc", "d" * 64, url="https://example.com/"),
    ):
        with pytest.raises(InvalidLearning):
            await store.add_source(ME, bad, NOW)
    await store.mark_source(ME, page.id, "removed", NOW)
    # A removed source frees its hash.
    await store.add_source(ME, Source(uid(47), "再导入", "paste", "B+ 树……", sha), NOW)
