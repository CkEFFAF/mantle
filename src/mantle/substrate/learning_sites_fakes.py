"""Tenant-scoped snapshots with the global, non-reusable slugs of migration 0064."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_protocol import LearningConflict, LearningNotFound
from .learning_sites_protocol import Site


class InMemorySiteStore:
    def __init__(self) -> None:
        self.books: set[tuple[UUID, UUID]] = set()
        self._sites: dict[tuple[UUID, UUID], Site] = {}

    async def sites(self, ctx: TenantContext, book_id: UUID | None = None) -> list[Site]:
        rows = [
            deepcopy(s)
            for (owner, _), s in self._sites.items()
            if owner == ctx.user_id and (book_id is None or book_id == s.book_id)
        ]
        return sorted(rows, key=lambda s: s.published_at, reverse=True)[:100]

    async def publish(self, ctx: TenantContext, site: Site) -> Site:
        if (ctx.user_id, site.book_id) not in self.books:
            raise LearningNotFound
        key = (ctx.user_id, site.id)
        if key in self._sites or any(s.slug == site.slug for s in self._sites.values()):
            raise LearningConflict(1)
        saved = replace(site, revoked_at=None)
        await self.revoke(ctx, site.book_id, site.published_at)
        self._sites[key] = deepcopy(saved)
        return saved

    async def revoke(self, ctx: TenantContext, book_id: UUID, now: datetime) -> bool:
        for key, site in self._sites.items():
            if key[0] == ctx.user_id and site.book_id == book_id and site.revoked_at is None:
                self._sites[key] = replace(site, revoked_at=now)
                return True
        return False
