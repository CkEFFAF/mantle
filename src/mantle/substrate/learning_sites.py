"""Learning public sites (0064). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .learning_protocol import LearningConflict, LearningNotFound
from .learning_sites_protocol import Site
from .registry import tenant_query

_S = "id,book_id,slug,manifest,published_at,revoked_at"
_LIST = (
    "SELECT "
    + _S
    + " FROM public.learn_sites WHERE owner_id=$1 AND ($2::uuid IS NULL OR book_id=$2)"
    " ORDER BY (revoked_at IS NULL) DESC, published_at DESC LIMIT 100"
)
_LOCK_BOOK = "SELECT status FROM public.learn_books WHERE owner_id=$1 AND id=$2 FOR UPDATE"
_STATE = (
    "SELECT count(*), coalesce(max(slug) FILTER (WHERE revoked_at IS NULL), '')"
    " FROM public.learn_sites WHERE owner_id=$1 AND book_id=$2"
)
_REVOKE = "UPDATE public.learn_sites SET revoked_at=$3 WHERE owner_id=$1 AND book_id=$2 AND revoked_at IS NULL AND ($4::text IS NULL OR slug=$4) RETURNING id"
_NEW = (
    "INSERT INTO public.learn_sites(owner_kind,owner_id,id,book_id,slug,manifest,published_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6) RETURNING " + _S
)
_PUBLIC = "SELECT manifest, published_at FROM public.mantle_learning_site($1)"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _site(r: asyncpg.Record) -> Site:
    return Site(
        r["id"],
        r["book_id"],
        r["slug"],
        _json(r["manifest"]) or {},
        r["published_at"],
        r["revoked_at"],
    )


async def public_site(db: Database, slug: str) -> tuple[JsonObject, datetime] | None:
    """A live site's manifest, read before any session exists."""
    async with db.unscoped_transaction() as conn:
        row = await conn.fetchrow(_PUBLIC, slug)
    return (_json(row["manifest"]), row["published_at"]) if row else None


class PostgresSiteStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def sites(self, ctx: TenantContext, book_id: UUID | None = None) -> list[Site]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_site(r) for r in await conn.fetch(_LIST, ctx.user_id, book_id)]

    @tenant_query
    async def publication(self, ctx: TenantContext, book_id: UUID) -> tuple[int, str]:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_STATE, ctx.user_id, book_id)
            assert row is not None
            return row[0], row[1]

    @tenant_query
    async def publish(
        self,
        ctx: TenantContext,
        site: Site,
        *,
        expected_slug: str | None = None,
        expected_count: int | None = None,
    ) -> Site:
        async with self._db.tenant_transaction(ctx) as conn:
            status = await conn.fetchval(_LOCK_BOOK, ctx.user_id, site.book_id)
            if status is None:
                raise LearningNotFound
            if status == "archived":
                raise LearningConflict(1)
            # A concurrent publish followed by withdrawal also invalidates the preview.
            if expected_count is not None and expected_count != await conn.fetchval(
                _STATE, ctx.user_id, site.book_id
            ):
                raise LearningConflict(1)
            if expected_slug != "":
                revoked = await conn.fetchval(
                    _REVOKE, ctx.user_id, site.book_id, site.published_at, expected_slug
                )
                if expected_slug is not None and revoked is None:
                    raise LearningConflict(1)
            try:
                row = await conn.fetchrow(
                    _NEW,
                    ctx.user_id,
                    site.id,
                    site.book_id,
                    site.slug,
                    dict(site.manifest),
                    site.published_at,
                )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _site(row)

    @tenant_query
    async def revoke(
        self, ctx: TenantContext, book_id: UUID, now: datetime, *, expected_slug: str | None = None
    ) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.fetchval(_LOCK_BOOK, ctx.user_id, book_id)
            return (
                await conn.fetchval(_REVOKE, ctx.user_id, book_id, now, expected_slug) is not None
            )
