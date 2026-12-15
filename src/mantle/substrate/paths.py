"""Device topology. Only the enrolled owner can name either end."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .paths_protocol import LinkConflict, LinkMissing, LinkStatus, PathLink
from .registry import tenant_query


def _link(row: asyncpg.Record) -> PathLink:
    return PathLink(
        row["id"],
        row["from_device"],
        row["to_device"],
        row["kind"],
        row["alias"],
        row["created_at"],
        row["status"],
        row["last_probe_at"],
        row["rtt_ms"],
        row["bandwidth_mbps"],
    )


class PostgresPathStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def links(self, ctx: TenantContext) -> list[PathLink]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                _link(row)
                for row in await conn.fetch("SELECT * FROM public.device_links ORDER BY id")
            ]

    @tenant_query
    async def add(self, ctx: TenantContext, link: PathLink) -> PathLink:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    """
                    INSERT INTO public.device_links(owner_kind,owner_id,id,from_device,to_device,kind,alias,created_at)
                    SELECT 'user',$1,$2,$3,$4,$5,$6,$7 WHERE
                    EXISTS(SELECT 1 FROM public.devices WHERE id=$3 AND owner_id=$1 AND revoked_at IS NULL)
                    AND ($4::uuid IS NULL OR EXISTS(SELECT 1 FROM public.devices WHERE id=$4 AND owner_id=$1 AND revoked_at IS NULL))
                    RETURNING *
                """,
                    ctx.user_id,
                    link.id,
                    link.from_device,
                    link.to_device,
                    link.kind,
                    link.alias,
                    link.created_at,
                )
            except (asyncpg.UniqueViolationError, asyncpg.CheckViolationError):
                raise LinkConflict from None
            if row is None:
                raise LinkMissing
            return _link(row)

    @tenant_query
    async def probe(
        self,
        ctx: TenantContext,
        link: UUID,
        target: UUID | None,
        status: LinkStatus,
        now: datetime,
        rtt: float | None,
        bandwidth: float | None = None,
    ) -> PathLink:
        async with self._db.tenant_transaction(ctx) as conn:
            if target is not None and not await conn.fetchval(
                "SELECT 1 FROM public.devices WHERE id=$1 AND revoked_at IS NULL FOR SHARE", target
            ):
                raise LinkMissing
            row = await conn.fetchrow(
                """
                UPDATE public.device_links SET to_device=COALESCE(to_device,$2),status=$3,
                last_probe_at=$4,rtt_ms=$5,bandwidth_mbps=COALESCE($6,bandwidth_mbps)
                WHERE id=$1 AND ($2::uuid IS NULL OR (from_device<>$2 AND (to_device IS NULL OR to_device=$2)))
                AND (last_probe_at IS NULL OR last_probe_at<=$4)
                RETURNING *
            """,
                link,
                target,
                status,
                now,
                rtt,
                bandwidth,
            )
            if row is None:
                if await conn.fetchval("SELECT 1 FROM public.device_links WHERE id=$1", link):
                    raise LinkConflict
                raise LinkMissing
            return _link(row)

    @tenant_query
    async def rate(
        self, ctx: TenantContext, link: UUID, target: UUID, stamp: datetime, mbps: float
    ) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            return bool(
                await conn.fetchval(
                    """
                UPDATE public.device_links SET bandwidth_mbps=$4
                WHERE id=$1 AND to_device=$2 AND last_probe_at=$3 AND status='online'
                AND EXISTS(SELECT 1 FROM public.devices WHERE id=$2 AND revoked_at IS NULL)
                RETURNING true
            """,
                    link,
                    target,
                    stamp,
                    mbps,
                )
            )

    @tenant_query
    async def remove(self, ctx: TenantContext, link: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(
                "DELETE FROM public.device_links WHERE id=$1 RETURNING id", link
            ):
                raise LinkMissing
