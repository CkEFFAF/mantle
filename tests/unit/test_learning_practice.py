"""Practice: FSRS with angle caps, Feynman rings, interviews, mastery levels (L-10)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.learning.practice import (
    Practice,
    covered,
    level_of,
    next_angle,
    retrievability,
    schedule,
)
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_practice_fakes import InMemoryPracticeStore
from mantle.substrate.learning_practice_protocol import Evidence, ReviewState
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Link,
    Membership,
    Node,
    Space,
)

ME, THEM = TenantContext(UUID(int=6101)), TenantContext(UUID(int=6102))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def test_schedule_grows_and_respects_angle_caps() -> None:
    first = schedule(ReviewState(UUID(int=1)), 3, NOW, angles=6)
    second = schedule(first, 3, NOW + timedelta(days=4), angles=6)
    assert first.reps == 1 and second.reps == 2 and second.stability > first.stability
    assert second.due_at is not None and second.due_at - second.last_review_at > timedelta(days=4)  # type: ignore[operator]
    capped = schedule(first, 4, NOW + timedelta(days=4), angles=1)
    assert capped.due_at - capped.last_review_at <= timedelta(days=1)  # type: ignore[operator]
    two = schedule(first, 4, NOW + timedelta(days=4), angles=2)
    assert two.due_at - two.last_review_at <= timedelta(days=3)  # type: ignore[operator]
    lapse = schedule(second, 1, NOW + timedelta(days=30), angles=6)
    assert lapse.lapses == 1 and lapse.stability < second.stability
    assert 0.85 < retrievability(first, first.due_at) < 0.95 or first.due_at - NOW <= timedelta(
        days=1
    )  # type: ignore[arg-type,operator]
    assert (
        next_angle({"con", "ana"}) == "举例"
        and next_angle({"pre", "cause", "part", "ana", "con", "ex"}) is None
    )


def test_covered_matches_labels_and_aliases() -> None:
    chain = [{"keys": ["磁盘 IO", "IO"]}, {"keys": ["B+ 树", "B+tree"]}, {"keys": ["叶子链表"]}]
    assert covered("因为每次 io 很贵，所以用 b+tree", chain) == [0, 1]


async def world() -> tuple[Practice, dict[str, Node], Space]:
    counter = iter(range(1, 10_000))
    web = InMemoryLearningStore()
    store = InMemoryPracticeStore()
    p = Practice(store, web, lambda: UUID(int=0x6100_0000 + next(counter)), lambda: NOW)
    space = await web.save_space(ME, Space(UUID(int=0x61FF_0001), "MySQL", "interview"), NOW)
    nodes = {}
    for i, (label, gist) in enumerate(
        (("磁盘页", "按页读，一次 IO 很贵"), ("B+ 树", "多叉矮胖"), ("叶子链表", "叶子有序相连"))
    ):
        nodes[label] = await web.save_node(
            ME, Node(UUID(int=0x61AA_0000 + i), label, gist=gist), NOW
        )
        store.nodes.add((ME.user_id, nodes[label].id))
        await web.set_membership(ME, Membership(space.id, nodes[label].id), NOW)
    await web.save_link(
        ME, Link(UUID(int=0x61BB_0001), nodes["磁盘页"].id, nodes["B+ 树"].id, "cause"), NOW
    )
    await web.save_link(
        ME, Link(UUID(int=0x61BB_0002), nodes["叶子链表"].id, nodes["B+ 树"].id, "part"), NOW
    )
    return p, nodes, space


async def test_feynman_interview_and_mastery() -> None:
    p, nodes, space = await world()
    bpt = nodes["B+ 树"]
    item = await p.feynman(ME, bpt.id)
    assert [r["node_id"] for r in item.chain] == [
        str(nodes["磁盘页"].id),
        str(bpt.id),
        str(nodes["叶子链表"].id),
    ]
    assert (await p.feynman(ME, bpt.id)).id == item.id  # built once
    _, hit = await p.explain(ME, item.id, "B+ 树层数少")
    assert hit == [1]
    _, hit = await p.explain(ME, item.id, "磁盘页读一次很贵，所以 B+ 树做得矮，叶子链表方便范围查")
    assert hit == [0, 1, 2]
    talk = await p.start_interview(ME, bpt.id)
    talk = await p.answer(ME, talk.id, "B+ 树是多叉树")
    assert talk.passed is None and "follow_up" in talk.turns[-1]
    talk = await p.answer(ME, talk.id, "", hint=True)
    assert "hint" in talk.turns[-1]
    talk = await p.answer(ME, talk.id, "因为磁盘页按页读；叶子链表让范围查顺序读")
    assert talk.passed is True and talk.finished_at is not None
    with pytest.raises(LearningConflict):
        await p.answer(ME, talk.id, "再答一次")
    await p.review(ME, bpt.id, 3)
    levels = {m.node_id: m for m in await p.mastery(ME, space.id)}
    assert levels[bpt.id].level == 1 and levels[bpt.id].angles == 2  # needs 3 angles for L2
    with pytest.raises(InvalidLearning):
        await p.review(ME, bpt.id, 7)  # type: ignore[arg-type]
    for attempt in (
        p.feynman(THEM, bpt.id),
        p.review(THEM, bpt.id, 3),
        p.start_interview(THEM, bpt.id),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    due = await p.due(ME, space.id)
    assert {n.label for n, _, _ in due} == {"磁盘页", "叶子链表"}  # B+ 树 is not due yet


def test_levels_need_every_check() -> None:
    node = UUID(int=9)
    links = [
        Link(UUID(int=10 + i), node, UUID(int=50 + i), kind)
        for i, kind in enumerate(("pre", "cause", "part", "ana", "con", "ex"))
    ]
    review = schedule(schedule(ReviewState(node), 3, NOW, 6), 3, NOW + timedelta(days=3), 6)
    later = review.last_review_at  # retrievability is 1 right after a review
    evidence = [
        Evidence(UUID(int=90), node, "feynman_pass", {}, NOW),
        Evidence(UUID(int=91), node, "interview_pass", {}, NOW),
        Evidence(UUID(int=92), node, "interview_pass", {}, NOW),
    ]
    assert level_of(node, links, evidence, review, later).level == 4  # type: ignore[arg-type]
    assert level_of(node, links, evidence[:2], review, later).level == 3  # type: ignore[arg-type]
    assert level_of(node, links, evidence[:1], None, NOW).level == 2
    assert level_of(node, links[:2], evidence, review, later).level == 1  # type: ignore[arg-type]
    assert level_of(node, [], evidence, review, later).level == 0  # type: ignore[arg-type]
