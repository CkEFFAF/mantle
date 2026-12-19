"""PostgreSQL calendar feeds (0056). Every statement is fixed; values are parameters."""

from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .calendar_feeds_protocol import Feed
from .database import Database
from .registry import tenant_query

_ACTIVE = (
    "SELECT id,created_at,last_used_at FROM public.daily_calendar_feeds"
    " WHERE owner_id=$1 AND revoked_at IS NULL"
)
_REVOKE = (
    "UPDATE public.daily_calendar_feeds SET revoked_at=$2"
    " WHERE owner_id=$1 AND revoked_at IS NULL RETURNING id"
)
_NEW = (
    "INSERT INTO public.daily_calendar_feeds(owner_kind,owner_id,id,secret_hash,created_at)"
    " VALUES ('user',$1,$2,$3,$4) RETURNING id,created_at,last_used_at"
)
_TOUCH = (
    "UPDATE public.daily_calendar_feeds SET last_used_at=$3"
    " WHERE owner_id=$1 AND id=$2 AND revoked_at IS NULL"
    " AND (last_used_at IS NULL OR last_used_at < $3::timestamptz - interval '5 minutes')"
)
_IDENTITY = "SELECT owner_id, digest FROM public.mantle_calendar_feed($1)"


async def feed_identity(db: Database, feed_id: UUID) -> tuple[UUID, bytes] | None:
    """The owner and secret digest of an active feed, read before any session exists."""
    async with db.unscoped_transaction() as conn:
        row = await conn.fetchrow(_IDENTITY, feed_id)
    return (row["owner_id"], bytes(row["digest"])) if row else None


class PostgresFeedStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def active(self, ctx: TenantContext) -> Feed | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_ACTIVE, ctx.user_id)
        return Feed(row["id"], row["created_at"], row["last_used_at"]) if row else None

    @tenant_query
    async def rotate(self, ctx: TenantContext, feed_id: UUID, digest: bytes, now: datetime) -> Feed:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_REVOKE, ctx.user_id, now)
            row = await conn.fetchrow(_NEW, ctx.user_id, feed_id, digest, now)
        assert row is not None
        return Feed(row["id"], row["created_at"], row["last_used_at"])

    @tenant_query
    async def revoke(self, ctx: TenantContext, now: datetime) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            return await conn.fetchval(_REVOKE, ctx.user_id, now) is not None

    @tenant_query
    async def touch(self, ctx: TenantContext, feed_id: UUID, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_TOUCH, ctx.user_id, feed_id, now)
