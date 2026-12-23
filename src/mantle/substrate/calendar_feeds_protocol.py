"""Calendar subscription feeds: one active secret URL per account (D-06, 0056)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext


@dataclass(frozen=True, slots=True)
class Feed:
    id: UUID
    created_at: datetime
    last_used_at: datetime | None


class FeedStore(Protocol):
    async def active(self, ctx: TenantContext) -> Feed | None: ...

    async def rotate(self, ctx: TenantContext, feed_id: UUID, digest: bytes, now: datetime) -> Feed:
        """Revoke the current feed (if any) and start a new one with this secret digest."""
        ...

    async def revoke(self, ctx: TenantContext, now: datetime) -> bool: ...

    async def touch(self, ctx: TenantContext, feed_id: UUID, now: datetime) -> None: ...
