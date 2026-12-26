"""In-memory knowledge web with the same behaviour as ``PostgresLearningStore``."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.sensitivity import classify
from mantle.core.tenancy import TenantContext

from .learning_protocol import (
    KnownRelation,
    LearningConflict,
    LearningNotFound,
    Link,
    LinkStatus,
    Membership,
    Node,
    Settings,
    Source,
    SourceStatus,
    Space,
    SpaceInUse,
    check_link,
    check_node,
    check_settings,
    check_source,
    check_space,
)
from .protocol import UnitOfWork

type _Key = tuple[UUID, UUID]


def _stamp(created: datetime | None) -> float:
    return created.timestamp() if created else 0.0


class InMemoryLearningStore:
    def __init__(self) -> None:
        self.coaches: dict[UUID, UUID] = {}
        self.hidden_points: set[_Key] = set()
        self._spaces: dict[_Key, Space] = {}
        self._nodes: dict[_Key, Node] = {}
        self._members: dict[tuple[UUID, UUID, UUID], Membership] = {}
        self._links: dict[_Key, Link] = {}
        self._settings: dict[UUID, Settings] = {}
        self._sources: dict[_Key, Source] = {}

    async def spaces(self, ctx: TenantContext) -> list[Space]:
        found = [s for (owner, _), s in self._spaces.items() if owner == ctx.user_id]
        return sorted(found, key=lambda s: (_stamp(s.created_at), str(s.id)))

    async def save_space(
        self,
        ctx: TenantContext,
        space: Space,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Space:
        check_space(space)
        key = (ctx.user_id, space.id)
        current = self._spaces.get(key)
        if expected is None:
            if current is not None:
                raise LearningConflict(1)
            saved = replace(space, version=1, created_at=now)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(space, version=expected + 1, created_at=current.created_at)
        self._spaces[key] = saved
        return saved

    async def delete_space(
        self, ctx: TenantContext, space_id: UUID, *, only_empty: bool = False
    ) -> None:
        # Books, notes and visuals live in other fakes, so only the web itself is seen here.
        if (ctx.user_id, space_id) not in self._spaces:
            raise LearningNotFound
        if only_empty and (
            self._spaces[(ctx.user_id, space_id)].version != 1
            or any(k[0] == ctx.user_id and k[1] == space_id for k in self._members)
            or any(
                owner == ctx.user_id and source.space_id == space_id
                for (owner, _), source in self._sources.items()
            )
        ):
            raise SpaceInUse
        del self._spaces[(ctx.user_id, space_id)]
        for key in [k for k in self._members if k[0] == ctx.user_id and k[1] == space_id]:
            del self._members[key]

    async def nodes(
        self, ctx: TenantContext, *, ids: tuple[UUID, ...] | None = None, text: str | None = None
    ) -> list[Node]:
        needle = (text or "").strip().casefold()
        found = [
            n
            for (owner, _), n in self._nodes.items()
            if owner == ctx.user_id
            and (ids is None or n.id in ids)
            and (
                not needle
                or needle in n.label.casefold()
                or needle in n.sense.casefold()
                or any(needle in a.casefold() for a in n.aliases)
            )
        ]
        return sorted(found, key=lambda n: (_stamp(n.created_at), str(n.id)))

    async def save_node(
        self, ctx: TenantContext, node: Node, now: datetime, *, expected: int | None = None
    ) -> Node:
        check_node(node)
        key = (ctx.user_id, node.id)
        clash = any(
            owner == ctx.user_id
            and other.id != node.id
            and other.label.lower() == node.label.strip().lower()
            and other.sense == node.sense.strip()
            for (owner, _), other in self._nodes.items()
        )
        current = self._nodes.get(key)
        if expected is None:
            if current is not None or clash:
                raise LearningConflict(1)
            saved = replace(
                node, label=node.label.strip(), sense=node.sense.strip(), version=1, created_at=now
            )
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            if clash:
                raise LearningConflict(current.version)
            saved = replace(
                node,
                label=node.label.strip(),
                sense=node.sense.strip(),
                version=expected + 1,
                created_at=current.created_at,
            )
        self._nodes[key] = saved
        return saved

    async def delete_node(self, ctx: TenantContext, node_id: UUID) -> None:
        if self._nodes.pop((ctx.user_id, node_id), None) is None:
            raise LearningNotFound
        for member in [k for k in self._members if k[0] == ctx.user_id and k[2] == node_id]:
            del self._members[member]
        for key in [
            k
            for k, link in self._links.items()
            if k[0] == ctx.user_id and node_id in (link.src, link.dst)
        ]:
            del self._links[key]

    async def memberships(
        self, ctx: TenantContext, space_id: UUID | None = None
    ) -> list[Membership]:
        return [
            m
            for (owner, space, _), m in self._members.items()
            if owner == ctx.user_id and (space_id is None or space == space_id)
        ]

    async def set_membership(
        self, ctx: TenantContext, membership: Membership, now: datetime
    ) -> Membership:
        if (ctx.user_id, membership.space_id) not in self._spaces or (
            ctx.user_id,
            membership.node_id,
        ) not in self._nodes:
            raise LearningNotFound
        saved = replace(membership, joined_at=now if membership.state == "joined" else None)
        self._members[(ctx.user_id, membership.space_id, membership.node_id)] = saved
        return saved

    async def remove_membership(self, ctx: TenantContext, space_id: UUID, node_id: UUID) -> None:
        if self._members.pop((ctx.user_id, space_id, node_id), None) is None:
            raise LearningNotFound

    async def links(
        self,
        ctx: TenantContext,
        *,
        statuses: tuple[LinkStatus, ...] = ("accepted",),
        node_ids: tuple[UUID, ...] | None = None,
    ) -> list[Link]:
        found = [
            link
            for (owner, _), link in self._links.items()
            if owner == ctx.user_id
            and link.status in statuses
            and (node_ids is None or link.src in node_ids or link.dst in node_ids)
        ]
        return sorted(found, key=lambda link: (_stamp(link.created_at), str(link.id)))

    async def known_relations(
        self,
        ctx: TenantContext,
        text: str,
        *,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
        space_id: UUID | None = None,
    ) -> list[KnownRelation]:
        if not text.strip() or "\x00" in text:
            return []
        text = text.lower()
        nodes = {key: n for (owner, key), n in self._nodes.items() if owner == ctx.user_id}
        names: dict[str, set[UUID]] = defaultdict(set)
        for node in nodes.values():
            for name in (node.label, *node.aliases):
                term = name.strip().lower()
                if term and term in text:
                    names[term].add(node.id)

        joined: dict[UUID, set[UUID]] = defaultdict(set)
        memberships: dict[UUID, set[UUID]] = defaultdict(set)
        for m in await self.memberships(ctx, space_id):
            memberships[m.node_id].add(m.space_id)
            if m.state == "joined":
                joined[m.node_id].add(m.space_id)
        targets = {}
        for key in joined:
            node = nodes[key]
            matches = [
                name.strip()
                for name in (node.label, *node.aliases)
                if names.get(name.strip().lower()) == {key}
            ]
            if matches:
                targets[key] = max(matches, key=len)

        found = []
        for link in await self.links(ctx):
            if not link.verified or link.type == "undecided":
                continue
            src, dst = nodes[link.src], nodes[link.dst]
            for target, other in ((src, dst), (dst, src)):
                if bot_id is not None and (
                    self.coaches.get(ctx.user_id) != bot_id
                    or (ctx.user_id, target.id) in self.hidden_points
                    or (ctx.user_id, other.id) in self.hidden_points
                    or classify("\n".join((target.label, target.sense, target.gist))) == "sensitive"
                    or (
                        joined[other.id]
                        and classify("\n".join((other.label, other.sense, other.gist)))
                        == "sensitive"
                    )
                ):
                    continue
                if (
                    target.id in targets
                    and other.known_state == "confirmed"
                    and joined[target.id] & memberships[other.id]
                ):
                    row = KnownRelation(
                        link.id, src.label, dst.label, link.type, targets[target.id]
                    )
                    found.append((row, target.id))
        found.sort(key=lambda item: (-len(item[0].matched), item[0].id, item[1]))
        return [row for row, _ in found[:50]]

    async def get_link(self, ctx: TenantContext, link_id: UUID) -> Link:
        found = self._links.get((ctx.user_id, link_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_link(
        self, ctx: TenantContext, link: Link, now: datetime, *, expected: int | None = None
    ) -> Link:
        check_link(link)
        if (ctx.user_id, link.src) not in self._nodes or (ctx.user_id, link.dst) not in self._nodes:
            raise LearningNotFound
        key = (ctx.user_id, link.id)
        current = self._links.get(key)
        clash = link.status != "ignored" and any(
            owner == ctx.user_id
            and other.id != link.id
            and other.status != "ignored"
            and (other.src, other.dst, other.type) == (link.src, link.dst, link.type)
            for (owner, _), other in self._links.items()
        )
        if expected is None:
            if current is not None or clash:
                raise LearningConflict(1)
            saved = replace(link, version=1, created_at=now)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected or clash:
                raise LearningConflict(current.version)
            saved = replace(link, version=expected + 1, created_at=current.created_at)
        self._links[key] = saved
        return saved

    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None:
        if self._links.pop((ctx.user_id, link_id), None) is None:
            raise LearningNotFound

    async def settings(self, ctx: TenantContext) -> Settings:
        return self._settings.get(ctx.user_id, Settings())

    async def save_settings(
        self, ctx: TenantContext, settings: Settings, now: datetime, *, expected: int
    ) -> Settings:
        check_settings(settings)
        current = self._settings.get(ctx.user_id, Settings())
        if current.version != expected:
            raise LearningConflict(current.version)
        saved = replace(settings, version=expected + 1)
        self._settings[ctx.user_id] = saved
        return saved

    async def sources(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Source]:
        found = [
            replace(src, text="")
            for (owner, _), src in self._sources.items()
            if owner == ctx.user_id
            and src.status != "removed"
            and (space_id is None or src.space_id == space_id)
        ]
        return sorted(found, key=lambda x: (_stamp(x.created_at), str(x.id)), reverse=True)

    async def get_source(self, ctx: TenantContext, source_id: UUID) -> Source:
        found = self._sources.get((ctx.user_id, source_id))
        if found is None or found.status == "removed":
            raise LearningNotFound
        return found

    async def add_source(self, ctx: TenantContext, source: Source, now: datetime) -> Source:
        check_source(source)
        if source.space_id is not None and (ctx.user_id, source.space_id) not in self._spaces:
            raise LearningNotFound
        if any(
            owner == ctx.user_id and other.status != "removed" and other.sha256 == source.sha256
            for (owner, _), other in self._sources.items()
        ):
            raise LearningConflict(1)
        saved = replace(source, created_at=now, added_nodes=(), added_links=())
        self._sources[(ctx.user_id, source.id)] = saved
        return saved

    async def record_additions(
        self,
        ctx: TenantContext,
        source_id: UUID,
        nodes: tuple[UUID, ...],
        links: tuple[UUID, ...],
        now: datetime,
    ) -> Source:
        current = await self.get_source(ctx, source_id)
        saved = replace(
            current,
            added_nodes=tuple(dict.fromkeys((*current.added_nodes, *nodes))),
            added_links=tuple(dict.fromkeys((*current.added_links, *links))),
        )
        self._sources[(ctx.user_id, source_id)] = saved
        return saved

    async def mark_source(
        self, ctx: TenantContext, source_id: UUID, status: SourceStatus, now: datetime
    ) -> Source:
        current = await self.get_source(ctx, source_id)
        saved = replace(current, status=status)
        self._sources[(ctx.user_id, source_id)] = saved
        return saved
