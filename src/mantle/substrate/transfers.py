"""Fenced durable copy state. Store verified checksums only, never file bytes."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .registry import tenant_query
from .transfers_protocol import (
    MAX_PER_DEVICE,
    Change,
    Transfer,
    TransferBusy,
    TransferConflict,
    TransferMissing,
    advance,
)


def _item(row: asyncpg.Record) -> Transfer:
    return Transfer(
        row["id"],
        row["source_device"],
        row["source"]["path"],
        row["dest_device"],
        row["dest"]["path"],
        row["on_conflict"],
        row["chunk_size"],
        row["created_at"],
        row["updated_at"],
        row["status"],
        row["revision"],
        row["size"],
        row["bytes_done"],
        row["content_hash"],
        row["manifest_sha256"],
        row["error_code"],
        row["dest"].get("resolved", False),
        row["source_item"],
        row["source_version"],
        row["route"],
    )


async def _capacity(conn: Connection, item: Transfer) -> None:
    # Reserve both endpoints in a consistent order. No locks are held while copying.
    if item.source_item is not None and not await conn.fetchval(
        """
        SELECT id FROM public.library_items
        WHERE id=$1 AND current_version_id=$2 AND deleted_at IS NULL
          AND scope_id='user:' || owner_id::text FOR SHARE
        """,
        item.source_item,
        item.source_version,
    ):
        raise TransferMissing
    for device in sorted(item.devices()):
        if not await conn.fetchval(
            "SELECT id FROM public.devices WHERE id=$1 AND revoked_at IS NULL FOR SHARE", device
        ):
            raise TransferMissing
        await conn.execute(
            "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1,49))",
            str(device),
        )
        if (
            await conn.fetchval(
                """
           SELECT count(*) FROM public.transfers WHERE status IN ('running','verifying')
             AND (source_device=$1 OR dest_device=$1)
        """,
                device,
            )
            >= MAX_PER_DEVICE
        ):
            raise TransferBusy


class PostgresTransferStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def create(self, ctx: TenantContext, item: Transfer) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await _capacity(conn, item)
            source = (
                {"device": str(item.source_device), "path": item.source_path}
                if item.source_device is not None
                else {
                    "item": str(item.source_item),
                    "version": str(item.source_version),
                    "path": item.source_path,
                }
            )
            if not await conn.fetchrow(
                """
                INSERT INTO public.transfers(owner_kind,owner_id,id,source_device,dest_device,source,dest,on_conflict,
                    chunk_size,created_at,updated_at,status,revision,bytes_done,route,source_item,source_version)
                VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9,'running',0,0,$12,$10,$11)
                ON CONFLICT(owner_id,id) DO NOTHING
                RETURNING id, pg_catalog.pg_notify('mantle_transfers', owner_id::text)
            """,
                ctx.user_id,
                item.id,
                item.source_device,
                item.dest_device,
                source,
                {
                    "device": str(item.dest_device),
                    "path": item.dest_path,
                    "resolved": item.dest_resolved,
                },
                item.on_conflict,
                item.chunk_size,
                item.created_at,
                item.source_item,
                item.source_version,
                item.route,
            ):
                raise TransferConflict

    @tenant_query
    async def get(self, ctx: TenantContext, key: UUID) -> Transfer | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow("SELECT * FROM public.transfers WHERE id=$1", key)
            return _item(row) if row else None

    @tenant_query
    async def recent(self, ctx: TenantContext, *, devices_only: bool = False) -> list[Transfer]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                "SELECT * FROM public.transfers WHERE NOT $1::boolean OR source_device IS NOT NULL "
                "ORDER BY created_at DESC,id DESC LIMIT 100",
                devices_only,
            )
            return [_item(row) for row in rows]

    @tenant_query
    async def change(
        self, ctx: TenantContext, item: Transfer, request: Change, now: datetime
    ) -> Transfer:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM public.transfers WHERE id=$1 FOR UPDATE", item.id
            )
            if row is None:
                raise TransferMissing
            if _item(row) != item:
                raise TransferConflict
            chunks = None
            if request.status == "verifying":
                parts = await conn.fetch(
                    "SELECT sha256 FROM public.transfer_chunks WHERE transfer_id=$1 ORDER BY chunk_index",
                    item.id,
                )
                chunks = [part["sha256"] for part in parts]
            updated = advance(item, request, now, chunks)
            if updated.status == "running" and item.status != "running":
                await _capacity(conn, item)
            if request.reset:
                await conn.execute(
                    "DELETE FROM public.transfer_chunks WHERE transfer_id=$1", item.id
                )
            if received := request.chunks or ((request.chunk,) if request.chunk else ()):
                await conn.execute(
                    """
                    INSERT INTO public.transfer_chunks(owner_kind,owner_id,transfer_id,chunk_index,sha256,verified_at)
                    SELECT 'user',$1,$2,$3::int + part.n - 1,part.sha256,$5
                    FROM unnest($4::text[]) WITH ORDINALITY AS part(sha256,n)
                """,
                    ctx.user_id,
                    item.id,
                    item.bytes_done // item.chunk_size,
                    list(received),
                    now,
                )
            await conn.execute(
                """
               UPDATE public.transfers SET status=$2,revision=$3,size=$4,bytes_done=$5,content_hash=$6,
                 manifest_sha256=$7,error_code=$8,updated_at=$9,dest=$10,route=$11 WHERE id=$1
               RETURNING pg_catalog.pg_notify('mantle_transfers', owner_id::text)
            """,
                item.id,
                updated.status,
                updated.revision,
                updated.size,
                updated.bytes_done,
                updated.content_hash,
                updated.manifest_sha256,
                updated.error_code,
                now,
                {
                    "device": str(updated.dest_device),
                    "path": updated.dest_path,
                    "resolved": updated.dest_resolved,
                },
                updated.route,
            )
            return updated
