"""Practice and mastery (m31 §4.11; L-10): FSRS reviews, Feynman checks, interviews, levels.

Everything here is deterministic. Feynman questions and interview follow-ups walk the cause links
leading to a point; an explanation "covers" a ring when it mentions the ring's concept (its label
or an alias) — a keyword aid, which the interface says plainly. Mastery levels come from links
and evidence, never from a stored level.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_practice_protocol import (
    Evidence,
    Feynman,
    Interview,
    PracticeStore,
    ReviewState,
)
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Link,
    Node,
)

# FSRS-4.5 default parameters; target retention 90 %.
W = (
    0.4,
    0.6,
    2.4,
    5.8,
    4.93,
    0.94,
    0.86,
    0.01,
    1.49,
    0.14,
    0.94,
    2.18,
    0.05,
    0.34,
    1.26,
    0.29,
    2.61,
)
RETENTION = 0.9
DECAY, FACTOR = -0.5, 19 / 81
ANGLE_ORDER = ("con", "ana", "ex", "cause", "pre", "part")
ANGLE_NAME = {
    "pre": "前置",
    "cause": "因果",
    "part": "组成",
    "ana": "类比",
    "con": "对立",
    "ex": "举例",
}
MAX_FOLLOW_UPS = 4
# Migration 0060 holds the opening question, five answers, four follow-ups
# and two hints. Reserve all answer slots even if hints are taken up front.
MAX_INTERVIEW_TURNS = 12
MAX_HINTS = MAX_INTERVIEW_TURNS - (2 + 2 * MAX_FOLLOW_UPS)

type Rating = Literal[1, 2, 3, 4]
"""1 again, 2 hard, 3 good, 4 easy."""


def retrievability(state: ReviewState, now: datetime) -> float:
    if state.last_review_at is None or state.stability <= 0:
        return 0.0
    days = max(0.0, (now - state.last_review_at).total_seconds() / 86400)
    return float((1 + FACTOR * days / state.stability) ** DECAY)


def _interval(stability: float) -> float:
    return float(stability / FACTOR * (RETENTION ** (1 / DECAY) - 1))


def schedule(state: ReviewState, rating: Rating, now: datetime, angles: int) -> ReviewState:
    """One FSRS step; points seen from ≤ 1 angle come back within a day, 2 angles within 3."""
    if state.reps == 0 or state.stability <= 0:
        stability = W[rating - 1]
        difficulty = min(10.0, max(1.0, W[4] - (rating - 3) * W[5]))
    else:
        r = retrievability(state, now)
        difficulty = min(10.0, max(1.0, state.difficulty - W[6] * (rating - 3)))
        difficulty = W[7] * W[4] + (1 - W[7]) * difficulty
        if rating == 1:
            stability = (
                W[11]
                * difficulty ** (-W[12])
                * ((state.stability + 1) ** W[13] - 1)
                * math.exp(W[14] * (1 - r))
            )
        else:
            bonus = W[15] if rating == 2 else (W[16] if rating == 4 else 1.0)
            stability = state.stability * (
                1
                + math.exp(W[8])
                * (11 - difficulty)
                * state.stability ** (-W[9])
                * (math.exp(W[10] * (1 - r)) - 1)
                * bonus
            )
    days = max(1.0, _interval(stability))
    if angles <= 1:
        days = min(days, 1.0)
    elif angles == 2:
        days = min(days, 3.0)
    entry: JsonObject = {"at": now.isoformat(), "rating": rating}
    return replace(
        state,
        stability=round(stability, 4),
        difficulty=round(difficulty, 4),
        last_review_at=now,
        due_at=now + timedelta(days=round(days, 3)),
        reps=state.reps + 1,
        lapses=state.lapses + (1 if rating == 1 else 0),
        history=(*state.history, entry)[-50:],
    )


def angles_of(node_id: UUID, links: list[Link]) -> set[str]:
    return {
        link.type for link in links if node_id in (link.src, link.dst) and link.type != "undecided"
    }


def next_angle(have: set[str]) -> str | None:
    """Which kind of link to add next (m31 §4.11: opposite → analogy → example → cause → …)."""
    return next((ANGLE_NAME[t] for t in ANGLE_ORDER if t not in have), None)


def _keys(node: Node) -> list[str]:
    return [k for k in (node.label, *node.aliases) if k.strip()]


def chain_for(node: Node, links: list[Link], nodes: dict[UUID, Node]) -> list[JsonObject]:
    """The cause rings that explain ``node``: causes first (walking back up to 3 steps), then
    the point itself and its parts."""
    ring: list[JsonObject] = []
    seen = {node.id}
    frontier = [node.id]
    causes: list[UUID] = []
    for _ in range(3):
        nxt = []
        for here in frontier:
            for link in links:
                if (
                    link.type in ("cause", "pre")
                    and link.dst == here
                    and link.src not in seen
                    and link.src in nodes
                ):
                    seen.add(link.src)
                    causes.append(link.src)
                    nxt.append(link.src)
        frontier = nxt
    for nid in reversed(causes):
        other = nodes[nid]
        ring.append(
            {
                "text": other.gist or other.label,
                "node_id": str(nid),
                "keys": list[JsonValue](_keys(other)),
            }
        )
    ring.append(
        {
            "text": node.gist or node.label,
            "node_id": str(node.id),
            "keys": list[JsonValue](_keys(node)),
        }
    )
    for link in links:
        if (
            link.type == "part"
            and link.dst == node.id
            and link.src in nodes
            and link.src not in seen
        ):
            seen.add(link.src)
            part = nodes[link.src]
            ring.append(
                {
                    "text": part.gist or part.label,
                    "node_id": str(part.id),
                    "keys": list[JsonValue](_keys(part)),
                }
            )
    return ring[:8]


def interview_recap(item: Interview) -> tuple[str, list[UUID]]:
    """Only a completed interview may disclose the outline from its frozen chain."""
    if item.finished_at is None or not item.chain:
        return "", []
    # Share the speaking budget across all rings, including the conclusion.
    limit = max(1, (120 - 3 * (len(item.chain) - 1)) // len(item.chain))
    gaps: list[UUID] = []
    outline = []
    for i, ring in enumerate(item.chain):
        text = " ".join(str(ring.get("text") or "").split())
        if text:
            outline.append(text if len(text) <= limit else text[: limit - 1] + "…")
        node = ring.get("node_id")
        if i not in item.covered and isinstance(node, str):
            try:
                gaps.append(UUID(node))
            except ValueError:
                continue
    return " → ".join(outline)[:120], gaps


def covered(text: str, chain: tuple[JsonObject, ...] | list[JsonObject]) -> list[int]:
    lowered = text.casefold()
    return [
        i
        for i, item in enumerate(chain)
        if any(str(k).casefold() in lowered for k in item.get("keys", []) or [])  # type: ignore[union-attr]
    ]


@dataclass(frozen=True, slots=True)
class Mastery:
    node_id: UUID
    level: int
    confirmed_links: int
    angles: int
    checks: tuple[tuple[int, str, bool], ...]


@dataclass(frozen=True, slots=True)
class WeekActivity:
    links: int = 0
    reviews: int = 0
    feynman_pass: int = 0
    interview_pass: int = 0


def level_of(
    node_id: UUID,
    links: list[Link],
    evidence: list[Evidence],
    review: ReviewState | None,
    now: datetime,
) -> Mastery:
    confirmed = sum(
        1
        for link in links
        if node_id in (link.src, link.dst) and link.status == "accepted" and link.verified
    )
    angle_count = len(angles_of(node_id, [link for link in links if link.status == "accepted"]))
    kinds = [e.kind for e in evidence if e.node_id == node_id]
    # Untyped legacy results and retries cannot stand in for a specific assessment.
    passed = [
        e.ref.get("exam_kind") for e in evidence if e.node_id == node_id and e.kind == "exam_pass"
    ]
    understood = "feynman_pass" in kinds or "chapter" in passed
    remembered = (
        review is not None and review.reps >= 2 and retrievability(review, now) >= RETENTION
    )
    interviews = kinds.count("interview_pass") + int("comprehensive" in passed)
    checks = (
        (1, "至少 1 条确认过的联系", confirmed >= 1),
        (2, "3 种以上角度", angle_count >= 3),
        (2, "费曼因果链完整或章节考核 ≥ 80%", understood),
        (3, "复习 2 次以上且记得率 ≥ 90%", remembered),
        (3, "面试追问通过或综合考核 ≥ 80%", interviews >= 1),
        (4, "6 种角度齐全", angle_count >= 6),
        (4, "面试通过两次（综合考核最多替代一次）", interviews >= 2),
    )
    level = 0
    for target in (1, 2, 3, 4):
        if all(ok for lv, _, ok in checks if lv <= target):
            level = target
        else:
            break
    return Mastery(node_id, level, confirmed, angle_count, checks)


class Practice:
    def __init__(
        self,
        store: PracticeStore,
        web: LearningStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.web, self._ids, self._now = store, web, ids, now

    def now(self) -> datetime:
        return self._now()

    async def _node(self, ctx: TenantContext, node_id: UUID) -> Node:
        found = await self.web.nodes(ctx, ids=(node_id,))
        if not found:
            raise LearningNotFound
        return found[0]

    async def due(
        self, ctx: TenantContext, space_id: UUID | None, limit: int = 20
    ) -> list[tuple[Node, ReviewState | None, set[str]]]:
        """Points to review now: due ones first, then never reviewed points of the space."""
        if space_id is not None:
            ids = tuple(m.node_id for m in await self.web.memberships(ctx, space_id))
            nodes = await self.web.nodes(ctx, ids=ids) if ids else []
        else:
            nodes = await self.web.nodes(ctx)
        node_ids = tuple(n.id for n in nodes)
        states = {r.node_id: r for r in await self.store.reviews(ctx, node_ids)} if node_ids else {}
        links = await self.web.links(ctx, node_ids=node_ids) if node_ids else []
        now = self._now()
        # A rounded or minimum interval may outlast target retention. Reflect
        # the earlier deadline in the queue only; reading never changes a card.
        for node_id, state in states.items():
            if (
                state.reps > 0
                and state.last_review_at is not None
                and (state.due_at or now) > now
                and retrievability(state, now) < RETENTION
            ):
                deadline = state.last_review_at + timedelta(days=_interval(state.stability))
                states[node_id] = replace(state, due_at=deadline)
        due = [n for n in nodes if n.id in states and (states[n.id].due_at or now) <= now]
        fresh = [n for n in nodes if n.id not in states and n.known_state != "confirmed"]
        due.sort(key=lambda n: states[n.id].due_at or now)
        return [(n, states.get(n.id), angles_of(n.id, links)) for n in (due + fresh)[:limit]]

    async def enqueue(self, ctx: TenantContext, node_id: UUID) -> ReviewState:
        """Bring a gap forward without recording a rating or mastery evidence."""
        await self._node(ctx, node_id)
        return await self.store.enqueue(ctx, node_id, self._now())

    async def review(
        self, ctx: TenantContext, node_id: UUID, rating: Rating, *, expected_reps: int | None = None
    ) -> ReviewState:
        if rating not in (1, 2, 3, 4):
            raise InvalidLearning("rating")
        await self._node(ctx, node_id)
        current = next(iter(await self.store.reviews(ctx, (node_id,))), None)
        base = current or ReviewState(node_id)
        if expected_reps is not None and expected_reps != base.reps:
            raise LearningConflict(base.reps)
        links = await self.web.links(ctx, node_ids=(node_id,))
        now = self._now()
        return await self.store.save_review(
            ctx,
            schedule(base, rating, now, len(angles_of(node_id, links))),
            expected=current,
            evidence=Evidence(self._ids(), node_id, "review", {"rating": rating}, now),
        )

    async def feynman(self, ctx: TenantContext, node_id: UUID) -> Feynman:
        """The point's Feynman question, built from its cause links on first use."""
        found = await self.store.feynman(ctx, node_id)
        if found is not None:
            return found
        node = await self._node(ctx, node_id)
        nodes = {n.id: n for n in await self.web.nodes(ctx)}
        links = await self.web.links(ctx)
        chain = chain_for(node, links, nodes)
        question = f"用你自己的话讲清楚：为什么会有「{node.label}」？它是怎么起作用的？"
        try:
            return await self.store.save_feynman(
                ctx, Feynman(self._ids(), node_id, question, tuple(chain)), self._now()
            )
        except LearningConflict:
            again = await self.store.feynman(ctx, node_id)
            assert again is not None
            return again

    async def explain(
        self,
        ctx: TenantContext,
        feynman_id: UUID,
        text: str,
        *,
        expected_version: int | None = None,
    ) -> tuple[Feynman, list[int]]:
        item = await self.store.get_feynman(ctx, feynman_id)
        if expected_version is not None and expected_version != item.version:
            raise LearningConflict(item.version)
        if not text.strip() or len(text) > 4000 or "\x00" in text:
            raise InvalidLearning("text")
        hit = covered(text, item.chain)
        attempt: JsonObject = {
            "text": text[:4000],
            "covered": list[JsonValue](hit),
            "at": self._now().isoformat(),
        }
        saved = await self.store.save_feynman(
            ctx,
            replace(item, attempts=(*item.attempts, attempt)),
            self._now(),
            expected=item.version,
        )
        if item.chain and len(hit) == len(item.chain):
            await self.store.add_evidence(
                ctx,
                Evidence(
                    self._ids(),
                    item.node_id,
                    "feynman_pass",
                    {"feynman_id": str(item.id)},
                    self._now(),
                ),
            )
        return saved, hit

    async def start_interview(self, ctx: TenantContext, node_id: UUID) -> Interview:
        item = await self.feynman(ctx, node_id)
        node = await self._node(ctx, node_id)
        question = f"面试题：说说「{node.label}」。"
        return await self.store.save_interview(
            ctx,
            Interview(self._ids(), node_id, question, item.chain, ({"q": question},)),
            self._now(),
        )

    async def answer(
        self,
        ctx: TenantContext,
        interview_id: UUID,
        text: str,
        *,
        hint: bool = False,
        expected_version: int | None = None,
        coach: bool = False,
    ) -> Interview:
        """Record an answer; follow up on the first ring not covered yet (≤ 4 times), or finish.

        With ``coach`` the follow-up is left to the learning coach unless the keyword pass
        already finds every ring.
        """
        item = await self.store.get_interview(ctx, interview_id)
        if (
            item.finished_at is not None
            or (expected_version is not None and expected_version != item.version)
            or "a" in item.turns[-1]
        ):
            raise LearningConflict(item.version)
        if not hint and (not text.strip() or len(text) > 4000 or "\x00" in text):
            raise InvalidLearning("text")
        turns = list(item.turns)
        done = set(item.covered)
        if hint:
            missing = [i for i in range(len(item.chain)) if i not in done]
            if (
                not missing
                or sum("hint" in t for t in turns) >= MAX_HINTS
                or len(turns) >= MAX_INTERVIEW_TURNS
            ):
                raise LearningConflict(item.version)
            turns.append({"hint": str(item.chain[missing[0]].get("text", ""))[:200]})
            return await self.store.save_interview(
                ctx, replace(item, turns=tuple(turns)), self._now(), expected=item.version
            )
        done |= set(covered(text, item.chain))
        turns.append({"a": text[:4000]})
        if len(turns) > MAX_INTERVIEW_TURNS:
            raise LearningConflict(item.version)
        if (
            coach
            and len(done) < len(item.chain)
            and sum("follow_up" in turn for turn in turns) < MAX_FOLLOW_UPS
        ):
            # 0009 LS-5-9: the learning coach decides the next follow-up (learning.interview).
            return await self.store.save_interview(
                ctx,
                replace(item, turns=tuple(turns), covered=tuple(sorted(done))),
                self._now(),
                expected=item.version,
            )
        return await self._next_turn(ctx, item, turns, done, None, expected=item.version)

    async def _next_turn(
        self,
        ctx: TenantContext,
        item: Interview,
        turns: list[JsonObject],
        done: set[int],
        follow_up: str | None,
        *,
        expected: int,
    ) -> Interview:
        """Follow up on a gap (the coach's question, else the first missing ring) or finish."""
        missing = [i for i in range(len(item.chain)) if i not in done]
        follow_ups = sum(1 for t in turns if "follow_up" in t)
        finished = not missing or follow_ups >= MAX_FOLLOW_UPS
        if not finished:
            if not follow_up:
                gap = item.chain[missing[0]]
                keys = gap.get("keys") or []
                topic = str(keys[0]) if isinstance(keys, list) and keys else "这一步"
                follow_up = f"你还没讲到「{topic}」：它在这里起什么作用？"
            turns.append({"follow_up": follow_up})
        # Older sessions may already have taken more than two hints.
        if len(turns) > MAX_INTERVIEW_TURNS:
            raise LearningConflict(item.version)
        passed = not missing
        saved = await self.store.save_interview(
            ctx,
            replace(
                item,
                turns=tuple(turns),
                covered=tuple(sorted(done)),
                passed=passed if finished else None,
                finished_at=self._now() if finished else None,
            ),
            self._now(),
            expected=expected,
        )
        if finished and passed:
            await self.store.add_evidence(
                ctx,
                Evidence(
                    self._ids(),
                    item.node_id,
                    "interview_pass",
                    {"interview_id": str(item.id)},
                    self._now(),
                ),
            )
        return saved

    async def coach_turn(
        self,
        ctx: TenantContext,
        interview_id: UUID,
        turn: int,
        answer: str,
        rings: list[int],
        follow_up: str,
    ) -> Interview:
        """Apply the coach's judgment of the answer at ``turn`` (learning.interview)."""
        item = await self.store.get_interview(ctx, interview_id)
        turns = list(item.turns)
        if (
            item.finished_at is not None
            or len(turns) != turn + 1
            or turns[-1].get("a") != answer
            or any(not 0 <= i < len(item.chain) for i in rings)
        ):
            raise LearningConflict(item.version)
        done = set(item.covered) | set(rings)
        return await self._next_turn(
            ctx, item, turns, done, follow_up.strip()[:300] or None, expected=item.version
        )

    async def keyword_turn(
        self,
        ctx: TenantContext,
        interview_id: UUID,
        *,
        turn: int | None = None,
        answer: str | None = None,
    ) -> Interview:
        """The fallback when no coach can take the turn: the keyword follow-up."""
        item = await self.store.get_interview(ctx, interview_id)
        turns = list(item.turns)
        if (
            item.finished_at is not None
            or not turns
            or "a" not in turns[-1]
            or (turn is not None and (turn != len(turns) - 1 or answer != turns[-1]["a"]))
        ):
            raise LearningConflict(item.version)
        return await self._next_turn(
            ctx, item, turns, set(item.covered), None, expected=item.version
        )

    async def coach_check(
        self, ctx: TenantContext, feynman_id: UUID, attempt: int, text: str, rings: list[JsonObject]
    ) -> Feynman:
        """Record the coach's ring-by-ring check of one Feynman attempt (learning.feynman.check)."""
        item = await self.store.get_feynman(ctx, feynman_id)
        if attempt >= len(item.attempts) or item.attempts[attempt].get("text") != text:
            raise LearningConflict(item.version)
        hit = sorted(int(str(r["idx"])) for r in rings if r.get("covered"))
        attempts = list(item.attempts)
        attempts[attempt] = {
            **attempts[attempt],
            "checked": {"covered": list[JsonValue](hit), "rings": list[JsonValue](rings)},
        }
        saved = await self.store.save_feynman(
            ctx, replace(item, attempts=tuple(attempts)), self._now(), expected=item.version
        )
        keyword = attempts[attempt].get("covered")
        already = isinstance(keyword, list) and len(keyword) == len(item.chain)
        if item.chain and len(hit) == len(item.chain) and not already:
            await self.store.add_evidence(
                ctx,
                Evidence(
                    self._ids(),
                    item.node_id,
                    "feynman_pass",
                    {"feynman_id": str(item.id), "by": "coach"},
                    self._now(),
                ),
            )
        return saved

    async def mastery(self, ctx: TenantContext, space_id: UUID | None) -> list[Mastery]:
        points, _ = await self.snapshot(ctx, space_id)
        return points

    async def snapshot(
        self, ctx: TenantContext, space_id: UUID | None
    ) -> tuple[list[Mastery], WeekActivity]:
        """Reuse one set of evidence for mastery and observations since Monday UTC."""
        if space_id is not None:
            ids = tuple(m.node_id for m in await self.web.memberships(ctx, space_id))
        else:
            ids = tuple(n.id for n in await self.web.nodes(ctx))
        if not ids:
            return [], WeekActivity()
        links = await self.web.links(ctx, statuses=("accepted",), node_ids=ids)
        evidence = await self.store.evidence(ctx, ids)
        reviews = {r.node_id: r for r in await self.store.reviews(ctx, ids)}
        now = self._now()
        today = now.astimezone(UTC)
        monday = today.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=today.weekday()
        )
        recent = [e.kind for e in evidence if e.at is not None and monday <= e.at <= now]
        week = WeekActivity(
            links=sum(
                1
                for link in links
                if link.verified
                and link.created_at is not None
                and monday <= link.created_at <= now
            ),
            reviews=recent.count("review"),
            feynman_pass=recent.count("feynman_pass"),
            interview_pass=recent.count("interview_pass"),
        )
        return [level_of(nid, links, evidence, reviews.get(nid), now) for nid in ids], week
