"""Practice: FSRS with angle caps, Feynman rings, interviews, mastery levels (L-10)."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.learning.practice import (
    Practice,
    WeekActivity,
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


async def test_overview_counts_this_week_only_and_ignores_unverified_links() -> None:
    practice, nodes, space = await world()
    nid = nodes["B+ 树"].id
    monday = datetime(2026, 12, 14, tzinfo=UTC)
    step = timedelta(microseconds=1)
    for i, at in enumerate((monday - step, monday, NOW, NOW + step)):
        await practice.store.add_evidence(ME, Evidence(UUID(int=700 + i), nid, "review", at=at))
    await practice.store.add_evidence(ME, Evidence(UUID(int=710), nid, "feynman_pass", at=monday))
    await practice.store.add_evidence(ME, Evidence(UUID(int=711), nid, "interview_pass", at=NOW))
    await practice.web.save_link(
        ME, Link(UUID(int=712), nid, nodes["磁盘页"].id, "ex", verified=False), NOW
    )
    mastery, stats = await practice.snapshot(ME, space.id)
    assert stats == WeekActivity(links=2, reviews=2, feynman_pass=1, interview_pass=1)
    assert len(mastery) == 3
    assert await practice.snapshot(THEM, None) == ([], WeekActivity())


async def test_requeue_does_not_rate_and_old_ratings_conflict() -> None:
    p, nodes, space = await world()
    point = nodes["B+ 树"].id
    with pytest.raises(LearningNotFound):
        await p.enqueue(THEM, point)
    with pytest.raises(LearningNotFound):
        await p.review(THEM, point, 3, expected_reps=10)
    assert await p.enqueue(ME, point) == ReviewState(point, due_at=NOW)
    assert (await p.due(ME, space.id, 1))[0][0].id == point
    assert await p.store.evidence(ME) == []
    first = await p.review(ME, point, 3, expected_reps=0)
    with pytest.raises(LearningConflict):
        await p.review(ME, point, 1, expected_reps=0)
    assert await p.store.reviews(ME) == [first]
    assert await p.enqueue(ME, point) == replace(first, due_at=NOW)
    (proof,) = await p.store.evidence(ME)
    assert proof.node_id == point and proof.ref == {"rating": 3} and proof.at == NOW


async def test_low_retention_returns_before_rounded_interval_without_writes() -> None:
    p, nodes, space = await world()
    point = nodes["B+ 树"].id
    first = await p.review(ME, point, 1)
    assert first.due_at == NOW + timedelta(days=1)
    later = NOW + timedelta(hours=12)
    assert retrievability(first, later) < 0.9
    at_noon = Practice(p.store, p.web, lambda: UUID(int=5), lambda: later)
    [(node, due, _)] = await at_noon.due(ME, space.id, 1)
    assert node.id == point and due is not None and due.due_at is not None
    assert due.due_at <= later and due.reps == first.reps
    assert await p.store.reviews(ME) == [first]
    assert len(await p.store.evidence(ME)) == 1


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


async def test_one_feynman_submission_per_reviewed_version() -> None:
    p, nodes, _ = await world()
    item = await p.feynman(ME, nodes["B+ 树"].id)
    text = "磁盘页 B+ 树 叶子链表"
    with pytest.raises(LearningNotFound):
        await p.explain(THEM, item.id, text, expected_version=2)
    for invalid in ("   ", "x" * 4001, "x\x00y"):
        with pytest.raises(InvalidLearning):
            await p.explain(ME, item.id, invalid, expected_version=item.version)
    results = await asyncio.gather(
        *[p.explain(ME, item.id, text, expected_version=item.version) for _ in range(2)],
        return_exceptions=True,
    )
    assert sum(isinstance(result, LearningConflict) for result in results) == 1
    assert sum(isinstance(result, tuple) for result in results) == 1
    saved = await p.store.get_feynman(ME, item.id)
    assert saved.version == 2 and len(saved.attempts) == 1
    assert [e.kind for e in await p.store.evidence(ME)] == ["feynman_pass"]
    # Clients that do not yet send a version may still submit another explanation.
    updated, _ = await p.explain(ME, item.id, "少一环")
    assert updated.version == 3 and len(updated.attempts) == 2


async def test_two_hints_leave_room_for_every_follow_up_and_failure_is_final() -> None:
    p, nodes, _ = await world()
    talk = await p.start_interview(ME, nodes["B+ 树"].id)
    with pytest.raises(LearningNotFound):
        await p.answer(THEM, talk.id, "", hint=True, expected_version=2)
    for _ in range(2):
        talk = await p.answer(ME, talk.id, "", hint=True, expected_version=talk.version)
    assert len(talk.turns) == 3 and talk.version == 3
    for attempt in (
        p.answer(ME, talk.id, "", hint=True, expected_version=talk.version),
        p.answer(ME, talk.id, "", hint=True),
        p.answer(ME, talk.id, "磁盘页 B+ 树 叶子链表", expected_version=1),
    ):
        with pytest.raises(LearningConflict):
            await attempt
    assert await p.store.get_interview(ME, talk.id) == talk
    for _ in range(4):
        talk = await p.answer(ME, talk.id, "还没想好", expected_version=talk.version)
        assert talk.finished_at is None and "follow_up" in talk.turns[-1]
    talk = await p.answer(ME, talk.id, "还没想好", expected_version=talk.version)
    assert len(talk.turns) == 12 and talk.finished_at == NOW and talk.passed is False
    for hint in (True, False):
        with pytest.raises(LearningConflict):
            await p.answer(
                ME, talk.id, "磁盘页 B+ 树 叶子链表", hint=hint, expected_version=talk.version
            )
    assert await p.store.get_interview(ME, talk.id) == talk and not await p.store.evidence(ME)


async def test_stale_hint_and_replayed_interview_pass_do_not_add_evidence() -> None:
    p, nodes, _ = await world()
    talk = await p.start_interview(ME, nodes["B+ 树"].id)
    for invalid in ("", "x" * 4001, "x\x00y"):
        with pytest.raises(InvalidLearning):
            await p.answer(ME, talk.id, invalid)
    first = await p.answer(ME, talk.id, "B+ 树", expected_version=talk.version)
    with pytest.raises(LearningConflict):
        await p.answer(ME, talk.id, "", hint=True, expected_version=talk.version)
    passed = await p.answer(ME, talk.id, "磁盘页 叶子链表", expected_version=first.version)
    assert passed.finished_at == NOW and passed.passed
    with pytest.raises(LearningConflict):
        await p.answer(ME, talk.id, "磁盘页 叶子链表", expected_version=passed.version)
    assert [e.kind for e in await p.store.evidence(ME)] == ["interview_pass"]


async def test_old_interview_with_no_room_rejects_writes_instead_of_overflow() -> None:
    p, nodes, _ = await world()
    talk = await p.start_interview(ME, nodes["B+ 树"].id)
    old = await p.store.save_interview(
        ME, replace(talk, turns=talk.turns + ({"hint": "旧提示"},) * 11), NOW, expected=talk.version
    )
    for hint in (False, True):
        with pytest.raises(LearningConflict):
            await p.answer(ME, talk.id, "试答", hint=hint)
    assert await p.store.get_interview(ME, talk.id) == old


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
