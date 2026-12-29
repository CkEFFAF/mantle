"""In-memory research core store with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_protocol import (
    ALL_LISTED,
    LISTED,
    SIDE_LISTED,
    SIDE_TAG,
    CounterKind,
    Idea,
    Link,
    Repo,
    ResearchConflict,
    ResearchInUse,
    ResearchNotFound,
    Variant,
    check_idea,
    check_link,
    check_variant,
)


class InMemoryResearchStore:
    def __init__(self) -> None:
        self._ideas: dict[tuple[UUID, UUID], Idea] = {}
        self._variants: dict[tuple[UUID, UUID], Variant] = {}
        self._used: dict[UUID, datetime] = {}
        self._repos: dict[tuple[UUID, UUID], Repo] = {}
        self._links: dict[tuple[UUID, UUID], Link] = {}
        self._counters: dict[tuple[UUID, str, str], int] = {}

    async def ideas(self, ctx: TenantContext, scope_id: str | None = None) -> list[Idea]:
        rows = [
            i
            for (o, _), i in self._ideas.items()
            if o == ctx.user_id and (scope_id is None or i.scope_id == scope_id)
        ]
        return sorted(rows, key=lambda i: (i.updated_at or datetime.min, i.id), reverse=True)[:500]

    async def get_idea(self, ctx: TenantContext, idea_id: UUID) -> Idea:
        try:
            return self._ideas[(ctx.user_id, idea_id)]
        except KeyError:
            raise ResearchNotFound from None

    async def save_idea(
        self, ctx: TenantContext, idea: Idea, now: datetime, *, expected: int | None = None
    ) -> Idea:
        check_idea(idea)
        key = (ctx.user_id, idea.id)
        old = self._ideas.get(key)
        if expected is None and old is not None:
            raise ResearchConflict(old.version)
        if expected is not None:
            if old is None:
                raise ResearchNotFound
            if old.version != expected:
                raise ResearchConflict(old.version)
        scope = old.scope_id if old else idea.scope_id
        if any(
            o == ctx.user_id and i.id != idea.id and i.scope_id == scope and i.slug == idea.slug
            for (o, _), i in self._ideas.items()
        ):
            raise ResearchConflict(expected or 0)
        saved = replace(
            idea,
            scope_id=scope,
            title=idea.title.strip(),
            created_by=old.created_by if old else idea.created_by,
            version=(old.version + 1) if old else 1,
            created_at=old.created_at if old else now,
            updated_at=now,
        )
        self._ideas[key] = saved
        return saved

    def _forget(self, ctx: TenantContext, gone: set[UUID]) -> None:
        for key, link in list(self._links.items()):
            if key[0] == ctx.user_id and (link.src_id in gone or link.dst_id in gone):
                del self._links[key]

    async def delete_idea(self, ctx: TenantContext, idea_id: UUID, expected: int) -> None:
        idea = await self.get_idea(ctx, idea_id)
        if idea.version != expected:
            raise ResearchConflict(idea.version)
        own = await self.variants(ctx, idea_id, archived=True)
        if any(v.status in ("queued", "running") for v in own):
            raise ResearchInUse("running")
        self._forget(ctx, {idea_id, *(v.id for v in own)})
        for v in own:
            del self._variants[(ctx.user_id, v.id)]
        del self._ideas[(ctx.user_id, idea_id)]

    async def delete_variant(self, ctx: TenantContext, variant_id: UUID, expected: int) -> None:
        variant = await self.get_variant(ctx, variant_id)
        if variant.version != expected:
            raise ResearchConflict(variant.version)
        if variant.status in ("queued", "running"):
            raise ResearchInUse("running")
        self._forget(ctx, {variant_id})
        del self._variants[(ctx.user_id, variant_id)]
        for key, child in self._variants.items():
            if key[0] == ctx.user_id and child.parent_id == variant_id:
                self._variants[key] = replace(child, parent_id=None)

    async def variants(
        self, ctx: TenantContext, idea_id: UUID, *, archived: bool = False
    ) -> list[Variant]:
        rows = [
            v for (o, _), v in self._variants.items() if o == ctx.user_id and v.idea_id == idea_id
        ]
        idea = self._ideas.get((ctx.user_id, idea_id))
        side = idea is not None and SIDE_TAG in idea.tags
        rows.sort(
            key=lambda v: (v.status in ("queued", "running"), self._used[v.id], v.id), reverse=True
        )
        rows = rows[: ALL_LISTED if archived else SIDE_LISTED if side else LISTED]
        return sorted(rows, key=lambda v: (v.created_at or datetime.min, v.id))

    async def find_variant(self, ctx: TenantContext, idea_id: UUID, slug: str) -> Variant | None:
        for (owner, _), v in self._variants.items():
            if owner == ctx.user_id and v.idea_id == idea_id and v.slug == slug:
                return v
        return None

    async def count_variants(self, ctx: TenantContext, idea_id: UUID) -> int:
        return sum(
            o == ctx.user_id and v.idea_id == idea_id for (o, _), v in self._variants.items()
        )

    async def get_variant(self, ctx: TenantContext, variant_id: UUID) -> Variant:
        try:
            return self._variants[(ctx.user_id, variant_id)]
        except KeyError:
            raise ResearchNotFound from None

    async def save_variant(
        self, ctx: TenantContext, variant: Variant, now: datetime, *, expected: int | None = None
    ) -> Variant:
        check_variant(variant)
        if (ctx.user_id, variant.idea_id) not in self._ideas:
            raise ResearchNotFound
        if variant.parent_id is not None and (ctx.user_id, variant.parent_id) not in self._variants:
            raise ResearchNotFound
        key = (ctx.user_id, variant.id)
        old = self._variants.get(key)
        if expected is None and old is not None:
            raise ResearchConflict(old.version)
        if expected is not None:
            if old is None:
                raise ResearchNotFound
            if old.version != expected:
                raise ResearchConflict(old.version)
        idea_id = old.idea_id if old else variant.idea_id
        if any(
            o == ctx.user_id
            and v.id != variant.id
            and v.idea_id == idea_id
            and v.slug == variant.slug
            for (o, _), v in self._variants.items()
        ):
            raise ResearchConflict(expected or 0)
        saved = replace(
            variant,
            idea_id=idea_id,
            title=variant.title.strip(),
            created_by=old.created_by if old else variant.created_by,
            version=(old.version + 1) if old else 1,
            created_at=old.created_at if old else now,
        )
        self._variants[key] = saved
        self._used[saved.id] = now
        return saved

    async def repos(self, ctx: TenantContext, scope_id: str | None = None) -> list[Repo]:
        rows = [
            r
            for (o, _), r in self._repos.items()
            if o == ctx.user_id and (scope_id is None or r.scope_id == scope_id)
        ]
        return sorted(rows, key=lambda r: (r.name, r.id))

    async def save_repo(
        self, ctx: TenantContext, repo: Repo, now: datetime, *, expected: int | None = None
    ) -> Repo:
        key = (ctx.user_id, repo.id)
        old = self._repos.get(key)
        if expected is None and old is not None:
            raise ResearchConflict(old.version)
        if expected is not None:
            if old is None:
                raise ResearchNotFound
            if old.version != expected:
                raise ResearchConflict(old.version)
        saved = replace(
            repo,
            scope_id=old.scope_id if old else repo.scope_id,
            version=(old.version + 1) if old else 1,
        )
        self._repos[key] = saved
        return saved

    async def links(
        self,
        ctx: TenantContext,
        *,
        src_id: UUID | None = None,
        dst_id: UUID | None = None,
        dst_key: str | None = None,
    ) -> list[Link]:
        rows = [
            link
            for (o, _), link in self._links.items()
            if o == ctx.user_id
            and (src_id is None or link.src_id == src_id)
            and (dst_id is None or link.dst_id == dst_id)
            and (dst_key is None or link.dst_key == dst_key)
        ]
        return sorted(rows, key=lambda link: (link.created_at or datetime.min, link.id))

    async def add_link(self, ctx: TenantContext, link: Link, now: datetime) -> Link:
        check_link(link)
        for (o, _), existing in self._links.items():
            if o == ctx.user_id and (
                existing.src_kind,
                existing.src_id,
                existing.dst_kind,
                existing.dst_id,
                existing.dst_key,
                existing.rel,
            ) == (link.src_kind, link.src_id, link.dst_kind, link.dst_id, link.dst_key, link.rel):
                return existing
        saved = replace(link, created_at=now)
        self._links[(ctx.user_id, link.id)] = saved
        return saved

    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None:
        if self._links.pop((ctx.user_id, link_id), None) is None:
            raise ResearchNotFound

    async def next_code(self, ctx: TenantContext, scope_id: str, kind: CounterKind) -> int:
        key = (ctx.user_id, scope_id, kind)
        value = self._counters.get(key, 1)
        self._counters[key] = value + 1
        return value
