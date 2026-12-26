"""PostgreSQL record of library copies on devices."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .library_copies_protocol import (
    Copy,
    Host,
    HostError,
    HostUnavailable,
    HostUse,
    StoragePlan,
    StorageUse,
    StoredFile,
)
from .registry import tenant_query

# Copies count only on devices that are chosen to keep files and still belong to the owner.
_CHOSEN = """
    WITH chosen AS (
        SELECT h.device_id,h.role='main' AS main FROM public.library_hosts h JOIN public.devices d
          ON d.id=h.device_id AND d.owner_kind=h.owner_kind AND d.owner_id=h.owner_id
        WHERE h.owner_id=$1 AND d.revoked_at IS NULL
    ), need AS (
        SELECT least(coalesce((SELECT copies FROM public.library_storage WHERE owner_id=$1),2),
                     (SELECT count(*) FROM chosen))::int AS n,
               (SELECT count(*) FROM chosen WHERE main)::int AS m
    )
"""
_FILES = (
    _CHOSEN
    + """
    , held AS (
        SELECT c.sha256,array_agg(c.device_id ORDER BY c.device_id) AS devices,
               count(k.device_id)::int AS kept,count(*) FILTER (WHERE k.main)::int AS main,
               count(*) FILTER (WHERE NOT k.main)::int AS backups
        FROM public.blob_copies c JOIN public.devices d
          ON d.id=c.device_id AND d.owner_kind=c.owner_kind AND d.owner_id=c.owner_id
        LEFT JOIN chosen k ON k.device_id=c.device_id
        WHERE c.owner_id=$1 AND d.revoked_at IS NULL GROUP BY c.sha256
    ), files AS (
        SELECT b.sha256,b.size,b.cached,b.created_at,b.used_at,b.wanted_at,
               coalesce(h.devices,'{}'::uuid[]) AS holders,coalesce(h.kept,0) AS kept,need.n AS need,
               coalesce(h.main,0)<need.m AS no_main,
               coalesce(h.backups,0)<need.n-need.m AS no_backup
        FROM public.blobs b CROSS JOIN need LEFT JOIN held h ON h.sha256=b.sha256
        WHERE b.owner_id=$1 AND b.refcount>0
    )
"""
)
_NAME = """
    (SELECT i.name FROM public.file_versions v JOIN public.library_items i
       ON i.owner_id=v.owner_id AND i.id=v.item_id
     WHERE v.owner_id=$1 AND v.blob_sha256=f.sha256 ORDER BY v.id DESC LIMIT 1) AS name
"""
_ONE = _FILES + " SELECT f.*," + _NAME + " FROM files f WHERE f.sha256=$2"
_SHORT = (
    _FILES
    + " SELECT f.*,"
    + _NAME
    + """
    FROM files f WHERE (f.no_main OR f.no_backup) AND (f.cached OR f.holders && $2::uuid[])
      AND EXISTS(SELECT 1 FROM chosen k
                 WHERE k.device_id=ANY($2::uuid[]) AND k.device_id<>ALL(f.holders)
                   AND CASE WHEN k.main THEN f.no_main ELSE f.no_backup END)
    ORDER BY f.kept,f.created_at,f.sha256 LIMIT $3
"""
)
_WANTED = (
    _FILES
    + " SELECT f.*,"
    + _NAME
    + """
    FROM files f WHERE NOT f.cached AND (f.wanted_at IS NOT NULL OR f.need=0)
    ORDER BY f.wanted_at NULLS LAST,f.sha256 LIMIT $2
"""
)
_SURPLUS = (
    _FILES
    + """
    , aged AS (
        SELECT f.*,sum(size) OVER (
            ORDER BY size>$5,coalesce(used_at,created_at) DESC,sha256) AS running
        FROM files f WHERE f.cached
    )
    SELECT f.*,NULL::text AS name FROM aged f
    WHERE (f.running>$2 OR f.size>$5 AND coalesce(f.used_at,f.created_at)<$6)
      AND f.need>0 AND NOT f.no_main AND NOT f.no_backup AND f.created_at<$3
    ORDER BY f.running DESC LIMIT $4
"""
)
_ABSENT = (
    _FILES
    + " SELECT f.*,"
    + _NAME
    + """
    FROM files f WHERE NOT f.cached AND f.size<=$3 AND f.holders && $2::uuid[]
    ORDER BY f.created_at DESC,f.sha256 LIMIT $4
"""
)
_USE = (
    _FILES
    + """
    SELECT count(*) AS files,coalesce(sum(size),0)::bigint AS bytes,
        coalesce(sum(size) FILTER (WHERE cached),0)::bigint AS cached,
        count(*) FILTER (WHERE no_main OR no_backup) AS waiting,
        coalesce(sum(size) FILTER (WHERE no_main OR no_backup),0)::bigint AS waiting_bytes,
        count(*) FILTER (WHERE NOT cached AND cardinality(holders)=0) AS lost
    FROM files
"""
)
_SPARE = (
    _FILES
    + """
    SELECT c.sha256,c.device_id,c.path,c.file_version,c.size,c.checked_at
    FROM public.blob_copies c LEFT JOIN files f ON f.sha256=c.sha256
    WHERE c.owner_id=$1 AND c.device_id=ANY($2::uuid[]) AND (
        NOT EXISTS(SELECT 1 FROM public.blobs b WHERE b.owner_id=$1 AND b.sha256=c.sha256)
        OR (c.device_id NOT IN (SELECT device_id FROM chosen)
            AND CASE WHEN f.need>0 THEN NOT f.no_main AND NOT f.no_backup ELSE f.cached END))
    ORDER BY c.sha256,c.device_id LIMIT $3
"""
)
_EVICT = (
    _FILES
    + """
    UPDATE public.blobs b SET cached=false,wanted_at=NULL FROM files f
    WHERE b.owner_id=$1 AND b.sha256=$2 AND f.sha256=b.sha256
      AND b.cached AND b.refcount>0 AND f.need>0 AND NOT f.no_main AND NOT f.no_backup
    RETURNING true
"""
)


def _file(row: asyncpg.Record) -> StoredFile:
    return StoredFile(
        row["sha256"],
        row["size"],
        row["cached"],
        row["name"],
        row["created_at"],
        tuple(row["holders"]),
    )


class PostgresLibraryCopies:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def plan(self, ctx: TenantContext) -> StoragePlan:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                "SELECT copies,cache_bytes FROM public.library_storage WHERE owner_id=$1",
                ctx.user_id,
            )
            hosts = await conn.fetch(
                """SELECT h.device_id,h.folder,h.max_bytes,h.error,h.role
                   FROM public.library_hosts h JOIN public.devices d
                     ON d.id=h.device_id AND d.owner_kind=h.owner_kind AND d.owner_id=h.owner_id
                   WHERE h.owner_id=$1 AND d.revoked_at IS NULL ORDER BY h.device_id""",
                ctx.user_id,
            )
        kept = tuple(Host(**dict(host)) for host in hosts)
        if row is None:
            return StoragePlan(hosts=kept)
        return StoragePlan(row["copies"], row["cache_bytes"], kept)

    @tenant_query
    async def save_plan(self, ctx: TenantContext, plan: StoragePlan, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            chosen = [host.device_id for host in plan.hosts]
            found = await conn.fetchval(
                """SELECT count(*) FROM public.devices WHERE owner_kind='user' AND owner_id=$1
                   AND id=ANY($2::uuid[]) AND revoked_at IS NULL""",
                ctx.user_id,
                chosen,
            )
            if found != len(set(chosen)) or len(set(chosen)) != len(chosen):
                raise HostUnavailable
            await conn.execute(
                """INSERT INTO public.library_storage(owner_kind,owner_id,copies,cache_bytes,updated_at)
                   VALUES('user',$1,$2,$3,$4) ON CONFLICT (owner_id) DO UPDATE
                   SET copies=excluded.copies,cache_bytes=excluded.cache_bytes,
                       updated_at=excluded.updated_at""",
                ctx.user_id,
                plan.copies,
                plan.cache_bytes,
                now,
            )
            await conn.execute(
                "DELETE FROM public.library_hosts WHERE owner_id=$1 AND device_id<>ALL($2::uuid[])",
                ctx.user_id,
                chosen,
            )
            await conn.execute(
                "UPDATE public.library_hosts SET role='backup' WHERE owner_id=$1", ctx.user_id
            )
            await conn.executemany(
                """INSERT INTO public.library_hosts(owner_kind,owner_id,device_id,folder,max_bytes,role)
                   VALUES('user',$1,$2,$3,$4,$5) ON CONFLICT (owner_id,device_id) DO UPDATE
                   SET folder=excluded.folder,max_bytes=excluded.max_bytes,
                       role=excluded.role,error=NULL""",
                [(ctx.user_id, h.device_id, h.folder, h.max_bytes, h.role) for h in plan.hosts],
            )

    @tenant_query
    async def host_error(self, ctx: TenantContext, device: UUID, error: HostError | None) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """UPDATE public.library_hosts SET error=$3
                   WHERE owner_id=$1 AND device_id=$2 AND error IS DISTINCT FROM $3""",
                ctx.user_id,
                device,
                error,
            )

    @tenant_query
    async def use(self, ctx: TenantContext) -> StorageUse:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_USE, ctx.user_id)
            hosts = await conn.fetch(
                """SELECT device_id,count(*) AS files,sum(size)::bigint AS bytes
                   FROM public.blob_copies WHERE owner_id=$1 GROUP BY device_id""",
                ctx.user_id,
            )
        assert row is not None
        return StorageUse(
            row["files"],
            row["bytes"],
            row["cached"],
            row["waiting"],
            row["waiting_bytes"],
            row["lost"],
            {h["device_id"]: HostUse(h["files"], h["bytes"]) for h in hosts},
        )

    @tenant_query
    async def file(self, ctx: TenantContext, sha: str) -> StoredFile | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_ONE, ctx.user_id, sha)
        return None if row is None else _file(row)

    @tenant_query
    async def copies(self, ctx: TenantContext, sha: str) -> list[Copy]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """SELECT c.sha256,c.device_id,c.path,c.file_version,c.size,c.checked_at
                   FROM public.blob_copies c LEFT JOIN public.library_hosts h
                     ON h.owner_id=c.owner_id AND h.device_id=c.device_id
                   WHERE c.owner_id=$1 AND c.sha256=$2
                   ORDER BY h.role='main' DESC NULLS LAST,c.device_id""",
                ctx.user_id,
                sha,
            )
        return [Copy(**dict(row)) for row in rows]

    @tenant_query
    async def short(
        self, ctx: TenantContext, online: Sequence[UUID], limit: int
    ) -> list[StoredFile]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_file(r) for r in await conn.fetch(_SHORT, ctx.user_id, list(online), limit)]

    @tenant_query
    async def wanted(self, ctx: TenantContext, limit: int) -> list[StoredFile]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_file(r) for r in await conn.fetch(_WANTED, ctx.user_id, limit)]

    @tenant_query
    async def spare(self, ctx: TenantContext, online: Sequence[UUID], limit: int) -> list[Copy]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SPARE, ctx.user_id, list(online), limit)
        return [Copy(**dict(row)) for row in rows]

    @tenant_query
    async def stale(
        self, ctx: TenantContext, online: Sequence[UUID], before: datetime, limit: int
    ) -> list[Copy]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """SELECT sha256,device_id,path,file_version,size,checked_at
                   FROM public.blob_copies
                   WHERE owner_id=$1 AND device_id=ANY($2::uuid[]) AND checked_at<$3
                   ORDER BY checked_at,sha256 LIMIT $4""",
                ctx.user_id,
                list(online),
                before,
                limit,
            )
        return [Copy(**dict(row)) for row in rows]

    @tenant_query
    async def surplus(
        self,
        ctx: TenantContext,
        keep_bytes: int,
        before: datetime,
        limit: int,
        *,
        small: int = 0,
        idle: datetime | None = None,
    ) -> list[StoredFile]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SURPLUS, ctx.user_id, keep_bytes, before, limit, small, idle)
        return [_file(row) for row in rows]

    @tenant_query
    async def absent(
        self, ctx: TenantContext, online: Sequence[UUID], small: int, limit: int
    ) -> list[StoredFile]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_ABSENT, ctx.user_id, list(online), small, limit)
        return [_file(row) for row in rows]

    @tenant_query
    async def evict(self, ctx: TenantContext, sha: str) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            gone = await conn.fetchval(_EVICT, ctx.user_id, sha)
        return gone is True

    @tenant_query
    async def restored(self, ctx: TenantContext, sha: str, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """UPDATE public.blobs SET cached=true,wanted_at=NULL,used_at=$3
                   WHERE owner_id=$1 AND sha256=$2""",
                ctx.user_id,
                sha,
                now,
            )

    @tenant_query
    async def want(self, ctx: TenantContext, sha: str, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """UPDATE public.blobs SET cached=false,wanted_at=coalesce(wanted_at,$3)
                   WHERE owner_id=$1 AND sha256=$2 AND refcount>0""",
                ctx.user_id,
                sha,
                now,
            )

    @tenant_query
    async def touch(self, ctx: TenantContext, sha: str, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(
                "UPDATE public.blobs SET used_at=$3 WHERE owner_id=$1 AND sha256=$2",
                ctx.user_id,
                sha,
                now,
            )

    @tenant_query
    async def keep(self, ctx: TenantContext, copy: Copy) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """INSERT INTO public.blob_copies(owner_kind,owner_id,sha256,device_id,path,
                       file_version,size,created_at,checked_at)
                   VALUES('user',$1,$2,$3,$4,$5,$6,$7,$7)
                   ON CONFLICT (owner_id,sha256,device_id) DO UPDATE SET path=excluded.path,
                       file_version=excluded.file_version,checked_at=excluded.checked_at""",
                ctx.user_id,
                copy.sha256,
                copy.device_id,
                copy.path,
                copy.file_version,
                copy.size,
                copy.checked_at,
            )

    @tenant_query
    async def forget(self, ctx: TenantContext, sha: str, device: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """DELETE FROM public.blob_copies
                   WHERE owner_id=$1 AND sha256=$2 AND device_id=$3""",
                ctx.user_id,
                sha,
                device,
            )
