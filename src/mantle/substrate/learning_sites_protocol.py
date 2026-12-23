"""Learning public sites (m31 §2.8; L-12): published read-only snapshots of finalized chapters."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext


@dataclass(frozen=True, slots=True)
class Site:
    id: UUID
    book_id: UUID
    slug: str
    manifest: JsonObject
    published_at: datetime
    revoked_at: datetime | None = None


class SiteStore(Protocol):
    async def sites(self, ctx: TenantContext, book_id: UUID | None = None) -> list[Site]: ...

    async def publication(self, ctx: TenantContext, book_id: UUID) -> tuple[int, str]:
        """Monotonic publication count and current slug, or empty if offline."""
        ...

    async def publish(
        self,
        ctx: TenantContext,
        site: Site,
        *,
        expected_slug: str | None = None,
        expected_count: int | None = None,
    ) -> Site:
        """Compare the live slug and replace it. Empty expects no site, None is unconditional."""
        ...

    async def revoke(
        self, ctx: TenantContext, book_id: UUID, now: datetime, *, expected_slug: str | None = None
    ) -> bool: ...
