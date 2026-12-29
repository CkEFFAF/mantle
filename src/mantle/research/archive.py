"""Ideas, variants, links and refs (m32 §4.1, §4.7; R-01).

Variants form a lineage; a parent may belong to another idea of the project and the lineage may not
loop. Deriving copies the parent's config and code refs unless given. Structural fields keep
``origin=field`` links; ``[[…]]`` mentions in text keep ``origin=mention`` links (replaced on each
save). Manual links are the only ones a person can delete.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_protocol import (
    SIDE_LISTED,
    SIDE_TAG,
    Idea,
    InvalidResearch,
    Link,
    LinkOrigin,
    ResearchNotFound,
    ResearchStore,
    Variant,
    check_scope,
)
from mantle.substrate.research_refs_protocol import refs_in

from .starting_point import named, said_start


@dataclass(frozen=True, slots=True)
class Backlinks:
    groups: dict[str, list[Link]]
    totals: dict[str, int]


@dataclass(frozen=True, slots=True)
class Tree:
    idea: Idea
    variants: list[Variant]
    archived: int = 0  # side jobs left out of ``variants``


def _matches(q: str, idea: Idea, variants: list[Variant]) -> bool:
    q = q.casefold()
    hay = [idea.title, idea.slug, idea.origin, idea.conclusion, *idea.tags]
    for v in variants:
        hay += [v.title, v.slug, v.change_summary, v.result_summary]
    return any(q in h.casefold() for h in hay)


class Archive:
    def __init__(
        self, store: ResearchStore, ids: Callable[[], UUID], now: Callable[[], datetime]
    ) -> None:
        self.store, self._ids, self._now = store, ids, now

    def new_id(self) -> UUID:
        return self._ids()

    def now(self) -> datetime:
        return self._now()

    async def tree(
        self,
        ctx: TenantContext,
        scope_id: str | None,
        *,
        q: str | None = None,
        status: str | None = None,
        archived: bool = False,
    ) -> list[Tree]:
        result: list[Tree] = []
        for idea in await self.store.ideas(ctx, scope_id):
            if status is not None and idea.status != status:
                continue
            variants = await self.store.variants(ctx, idea.id, archived=archived)
            if q and not _matches(q, idea, variants):
                continue
            result.append(Tree(idea, variants, await self.left_out(ctx, idea, variants)))
        return result

    async def left_out(self, ctx: TenantContext, idea: Idea, listed: list[Variant]) -> int:
        """How many side jobs of the idea are archived (``ResearchStore.variants``)."""
        if SIDE_TAG not in idea.tags or len(listed) < SIDE_LISTED:
            return 0
        return max(0, await self.store.count_variants(ctx, idea.id) - len(listed))

    async def create_idea(
        self,
        ctx: TenantContext,
        scope_id: str,
        slug: str,
        title: str,
        *,
        origin: str = "",
        tags: tuple[str, ...] = (),
        created_by: JsonObject | None = None,
        source: tuple[str, UUID] | None = None,
    ) -> Idea:
        check_scope(ctx, scope_id)
        idea = await self.store.save_idea(
            ctx,
            Idea(
                self._ids(),
                scope_id,
                slug,
                title,
                origin,
                "idea",
                tags,
                created_by=created_by or {"kind": "user"},
            ),
            self._now(),
        )
        if source is not None:
            await self.link(
                ctx, "idea", idea.id, source[0], "source", dst_id=source[1], origin="field"
            )
        await self.sync_mentions(ctx, "idea", idea.id, scope_id, origin)
        return idea

    async def update_idea(self, ctx: TenantContext, idea: Idea, expected: int) -> Idea:
        saved = await self.store.save_idea(ctx, idea, self._now(), expected=expected)
        await self.sync_mentions(
            ctx, "idea", saved.id, saved.scope_id, saved.origin + "\n" + saved.conclusion
        )
        return saved

    async def _lineage_ok(
        self, ctx: TenantContext, scope_id: str, variant_id: UUID, parent_id: UUID | None
    ) -> None:
        seen, here = {variant_id}, set[UUID]()
        current = parent_id
        while current is not None:
            if current in seen:
                raise InvalidResearch("parent_id")
            seen.add(current)
            parent = await self.store.get_variant(ctx, current)
            if parent.idea_id not in here:
                if (await self.store.get_idea(ctx, parent.idea_id)).scope_id != scope_id:
                    raise InvalidResearch("parent_id")
                here.add(parent.idea_id)
            current = parent.parent_id
            if len(seen) > 256:
                raise InvalidResearch("parent_id")

    async def said_start(
        self, ctx: TenantContext, scope_id: str, idea_slug: str, change: str
    ) -> UUID | None:
        """The variant a change says it was made on, when nobody filled in the parent."""
        if not change.strip():
            return None
        known = named(
            [
                (i.slug, [(v.slug, v.id) for v in await self.store.variants(ctx, i.id)])
                for i in await self.store.ideas(ctx, scope_id)
                if SIDE_TAG not in i.tags
            ]
        )
        return said_start(change, idea_slug, known)

    async def derive(
        self,
        ctx: TenantContext,
        idea_id: UUID,
        slug: str,
        title: str,
        *,
        parent_id: UUID | None = None,
        change_summary: str = "",
        config: JsonObject | None = None,
        code_refs: tuple[JsonObject, ...] | None = None,
        created_by: JsonObject | None = None,
    ) -> Variant:
        idea = await self.store.get_idea(ctx, idea_id)
        variant_id = self._ids()
        parent: Variant | None = None
        if parent_id is not None:
            await self._lineage_ok(ctx, idea.scope_id, variant_id, parent_id)
            parent = await self.store.get_variant(ctx, parent_id)
        if (
            created_by
            and created_by.get("kind") == "bot"
            and parent is not None
            and not change_summary.strip()
        ):
            raise InvalidResearch("change_summary")
        if parent_id is None and SIDE_TAG not in idea.tags:
            # Only the link: config and code are copied from a parent that was chosen.
            parent_id = await self.said_start(ctx, idea.scope_id, idea.slug, change_summary)
        variant = await self.store.save_variant(
            ctx,
            Variant(
                variant_id,
                idea.id,
                slug,
                title,
                parent_id,
                change_summary,
                config if config is not None else dict(parent.config) if parent else {},
                code_refs if code_refs is not None else parent.code_refs if parent else (),
                created_by=created_by or {"kind": "user"},
            ),
            self._now(),
        )
        await self._field_links(ctx, variant)
        return variant

    async def update_variant(self, ctx: TenantContext, variant: Variant, expected: int) -> Variant:
        old = await self.store.get_variant(ctx, variant.id)
        if variant.parent_id != old.parent_id:
            scope = (await self.store.get_idea(ctx, old.idea_id)).scope_id
            await self._lineage_ok(ctx, scope, old.id, variant.parent_id)
        saved = await self.store.save_variant(
            ctx, replace(variant, idea_id=old.idea_id), self._now(), expected=expected
        )
        await self._field_links(ctx, saved)
        return saved

    async def _field_links(self, ctx: TenantContext, variant: Variant) -> None:
        for link in await self.store.links(ctx, src_id=variant.id):
            if link.origin == "field" and link.rel in ("derived_from", "uses_code"):
                await self.store.delete_link(ctx, link.id)
        if variant.parent_id is not None:
            await self.link(
                ctx,
                "variant",
                variant.id,
                "variant",
                "derived_from",
                dst_id=variant.parent_id,
                origin="field",
            )
        for ref in variant.code_refs:
            key = f"{ref.get('repo', '')}@{ref.get('commit')}:{ref.get('path')}"[:400]
            await self.link(
                ctx, "variant", variant.id, "code", "uses_code", dst_key=key, origin="field"
            )

    async def resolve(
        self, ctx: TenantContext, ref: str, scope_id: str | None
    ) -> tuple[Idea, Variant | None]:
        idea_slug, _, variant_slug = ref.strip().partition("/")
        ideas = [i for i in await self.store.ideas(ctx, scope_id) if i.slug == idea_slug]
        if len(ideas) != 1:
            raise ResearchNotFound
        idea = ideas[0]
        if not variant_slug:
            return idea, None
        variant = await self.store.find_variant(ctx, idea.id, variant_slug)
        if variant is None:
            raise ResearchNotFound
        return idea, variant

    async def sync_mentions(
        self, ctx: TenantContext, src_kind: str, src_id: UUID, scope_id: str, text: str
    ) -> list[Link]:
        for link in await self.store.links(ctx, src_id=src_id):
            if link.origin == "mention":
                await self.store.delete_link(ctx, link.id)
        made: list[Link] = []
        for ref in refs_in(text):
            if ref.kind in ("idea", "variant"):
                try:
                    idea, variant = await self.resolve(ctx, ref.raw, scope_id)
                except ResearchNotFound:
                    continue
                target, key = variant.id if variant else idea.id, None
                if target == src_id:
                    continue
            elif ref.id is None:
                target, key = None, f"{scope_id}#{ref.raw}"[:400]
            elif ref.anchor:
                target, key = None, f"{ref.id}#{ref.anchor}"
            else:
                target, key = ref.id, None
            made.append(
                await self.link(
                    ctx,
                    src_kind,
                    src_id,
                    ref.kind,
                    "mentions",
                    dst_id=target,
                    dst_key=key,
                    origin="mention",
                )
            )
        return made

    async def link(
        self,
        ctx: TenantContext,
        src_kind: str,
        src_id: UUID,
        dst_kind: str,
        rel: str,
        *,
        dst_id: UUID | None = None,
        dst_key: str | None = None,
        origin: LinkOrigin = "manual",
        created_by: JsonObject | None = None,
    ) -> Link:
        return await self.store.add_link(
            ctx,
            Link(
                self._ids(),
                src_kind,
                src_id,
                dst_kind,
                rel,
                dst_id,
                dst_key,
                origin,
                created_by or {"kind": "user"},
            ),
            self._now(),
        )

    async def unlink(self, ctx: TenantContext, link_id: UUID) -> None:
        for link in await self.store.links(ctx):
            if link.id == link_id:
                if link.origin != "manual":
                    raise InvalidResearch("origin")
                await self.store.delete_link(ctx, link_id)
                return
        raise ResearchNotFound

    async def backlinks(
        self, ctx: TenantContext, *, dst_id: UUID | None = None, dst_key: str | None = None
    ) -> Backlinks:
        if dst_id is None and dst_key is None:
            raise InvalidResearch("id")
        groups: dict[str, list[Link]] = {}
        totals: dict[str, int] = {}
        for link in await self.store.links(ctx, dst_id=dst_id, dst_key=dst_key):
            totals[link.src_kind] = totals.get(link.src_kind, 0) + 1
            bucket = groups.setdefault(link.src_kind, [])
            if len(bucket) < 50:
                bucket.append(link)
        return Backlinks(groups, totals)
