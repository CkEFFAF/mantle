"""Knowledge web service (m31 §4.2, §4.10; L-01): graph, paths, suggestions, decisions.

Suggestions from AI or materials are routed by the user's settings: confident links of the
allowed types are accepted but left unverified; the rest wait, shown ``ask_batch`` at a time in
order of value (connects to something known, brings an isolated point in, needs thinking,
uncertain). ``undecided`` links need a type before they can be accepted.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_protocol import (
    THINKING_TYPES,
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Link,
    LinkType,
    Membership,
    Node,
    Settings,
)

MAX_HOPS = 8


@dataclass(frozen=True, slots=True)
class Graph:
    nodes: list[Node]
    links: list[Link]
    memberships: list[Membership]
    suggestions: list[Link]
    """The next ``ask_batch`` suggested links, most valuable first."""
    pending: int
    """All suggested links, including the ones not shown yet."""
    unverified: int


@dataclass(frozen=True, slots=True)
class Decision:
    link_id: UUID
    action: Literal["accept", "ignore"]
    type: LinkType | None = None


def value(link: Link, known: set[UUID], degree: dict[UUID, int]) -> float:
    """How much a suggestion is worth the learner's attention (m31 §4.2)."""
    score = 0.0
    if link.src in known or link.dst in known:
        score += 2
    if degree.get(link.src, 0) == 0 or degree.get(link.dst, 0) == 0:
        score += 2
    if link.type in THINKING_TYPES:
        score += 1
    return score + (1 - link.confidence)


def route(link: Link, settings: Settings) -> Link:
    """Where an AI or material suggestion lands under the user's auto-accept settings."""
    if link.origin == "user":
        return replace(link, status="accepted", verified=True)
    if (
        link.type != "undecided"
        and link.type in settings.auto_types
        and link.confidence >= settings.auto_threshold
    ):
        return replace(link, status="accepted", verified=False)
    return replace(link, status="suggested", verified=False)


class Web:
    def __init__(
        self, store: LearningStore, ids: Callable[[], UUID], now: Callable[[], datetime]
    ) -> None:
        self.store, self._ids, self._now = store, ids, now

    def new_id(self) -> UUID:
        return self._ids()

    def now(self) -> datetime:
        return self._now()

    async def graph(
        self, ctx: TenantContext, *, space_id: UUID | None = None, include_todo: bool = True
    ) -> Graph:
        members = await self.store.memberships(ctx, space_id)
        if space_id is not None:
            members = [m for m in members if include_todo or m.state == "joined"]
            ids: tuple[UUID, ...] | None = tuple(m.node_id for m in members)
        else:
            ids = None
        nodes = await self.store.nodes(ctx, ids=ids)
        inside = {n.id for n in nodes}
        all_links = await self.store.links(ctx, statuses=("accepted", "suggested"), node_ids=ids)
        links = [
            link
            for link in all_links
            if link.status == "accepted" and link.src in inside and link.dst in inside
        ]
        suggested = [link for link in all_links if link.status == "suggested"]
        settings = await self.store.settings(ctx)
        known = {
            n.id for n in await self.store.nodes(ctx) if n.known_state in ("confirmed", "inferred")
        }
        degree: dict[UUID, int] = {}
        for link in links:
            degree[link.src] = degree.get(link.src, 0) + 1
            degree[link.dst] = degree.get(link.dst, 0) + 1
        ranked = sorted(suggested, key=lambda link: value(link, known, degree), reverse=True)
        return Graph(
            nodes,
            links,
            members,
            ranked[: settings.ask_batch],
            len(suggested),
            sum(1 for link in links if not link.verified),
        )

    async def path(self, ctx: TenantContext, start: UUID, goal: UUID) -> list[UUID] | None:
        """Shortest chain of accepted links between two points, either direction, ≤ 8 hops."""
        names = {n.id for n in await self.store.nodes(ctx, ids=(start, goal))}
        if start not in names or goal not in names:
            raise LearningNotFound
        nearby: dict[UUID, set[UUID]] = {}
        for link in await self.store.links(ctx):
            nearby.setdefault(link.src, set()).add(link.dst)
            nearby.setdefault(link.dst, set()).add(link.src)
        previous: dict[UUID, UUID | None] = {start: None}
        queue = deque([(start, 0)])
        while queue:
            here, hops = queue.popleft()
            if here == goal:
                chain = [here]
                while (back := previous[chain[-1]]) is not None:
                    chain.append(back)
                return list(reversed(chain))
            if hops == MAX_HOPS:
                continue
            for there in sorted(nearby.get(here, ()), key=str):
                if there not in previous:
                    previous[there] = here
                    queue.append((there, hops + 1))
        return None

    async def suggest(self, ctx: TenantContext, link: Link) -> Link:
        """Store an AI or material suggestion, auto-accepting it when the settings allow."""
        routed = route(link, await self.store.settings(ctx))
        return await self.store.save_link(ctx, routed, self._now())

    async def connect(self, ctx: TenantContext, link: Link) -> Link:
        """A link the user drew themselves: accepted and verified."""
        return await self.store.save_link(
            ctx, replace(link, origin="user", status="accepted", verified=True), self._now()
        )

    async def decide(self, ctx: TenantContext, items: list[Decision]) -> list[tuple[UUID, str]]:
        """Accept (with a type if it had none) or ignore suggestions; one result per item."""
        results: list[tuple[UUID, str]] = []
        for item in items:
            try:
                link = await self.store.get_link(ctx, item.link_id)
                kind = item.type or link.type
                if item.action == "accept":
                    if kind == "undecided":
                        raise InvalidLearning("type")
                    changed = replace(link, type=kind, status="accepted", verified=True)
                else:
                    changed = replace(link, status="ignored", verified=False)
                await self.store.save_link(ctx, changed, self._now(), expected=link.version)
                results.append((item.link_id, "ok"))
            except LearningNotFound:
                results.append((item.link_id, "not_found"))
            except LearningConflict:
                results.append((item.link_id, "conflict"))
            except InvalidLearning:
                results.append((item.link_id, "needs_type"))
        return results

    async def verify(self, ctx: TenantContext, link_id: UUID, correct: bool, expected: int) -> None:
        """「对」marks an auto-accepted link verified; 「不对」withdraws it."""
        link = await self.store.get_link(ctx, link_id)
        if link.version != expected:
            raise LearningConflict(link.version)
        if correct:
            await self.store.save_link(
                ctx, replace(link, verified=True), self._now(), expected=expected
            )
        else:
            await self.store.delete_link(ctx, link_id)
