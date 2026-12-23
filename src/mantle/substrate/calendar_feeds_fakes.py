"""In-memory calendar feeds with the same behaviour as ``PostgresFeedStore``."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .calendar_feeds_protocol import Feed


class InMemoryFeedStore:
    def __init__(self) -> None:
        self._active: dict[UUID, tuple[Feed, bytes]] = {}

    def identity(self, feed_id: UUID) -> tuple[UUID, bytes] | None:
        for owner, (feed, digest) in self._active.items():
            if feed.id == feed_id:
                return owner, digest
        return None

    async def active(self, ctx: TenantContext) -> Feed | None:
        found = self._active.get(ctx.user_id)
        return found[0] if found else None

    async def rotate(self, ctx: TenantContext, feed_id: UUID, digest: bytes, now: datetime) -> Feed:
        feed = Feed(feed_id, now, None)
        self._active[ctx.user_id] = (feed, digest)
        return feed

    async def revoke(self, ctx: TenantContext, now: datetime) -> bool:
        return self._active.pop(ctx.user_id, None) is not None

    async def touch(self, ctx: TenantContext, feed_id: UUID, now: datetime) -> None:
        found = self._active.get(ctx.user_id)
        if found and found[0].id == feed_id:
            last = found[0].last_used_at
            if last is None or last < now - timedelta(minutes=5):
                self._active[ctx.user_id] = (replace(found[0], last_used_at=now), found[1])
