"""PostgreSQL store for device notes (0108)."""

from collections.abc import Collection, Mapping
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .device_notes_protocol import (
    MAX_NOTES,
    DeviceNote,
    NoteConflict,
    NoteLocked,
    NoteMissing,
    TooManyNotes,
)
from .registry import tenant_query

_COLUMNS = (
    "id,device_id,kind,title,body,trust,author_bot_id,author_name,version,created_at,checked_at"
)
_OF_DEVICE = (
    "SELECT "
    + _COLUMNS
    + " FROM public.device_notes WHERE owner_id=$1 AND device_id=$2"
    + " ORDER BY (trust='trusted') DESC,checked_at DESC,id"
)
_COUNTS = (
    "SELECT device_id,count(*) AS n FROM public.device_notes WHERE owner_id=$1 GROUP BY device_id"
)
_CONFIRMED = (
    "SELECT "
    + _COLUMNS
    + " FROM public.device_notes WHERE owner_id=$1 AND device_id=ANY($2::uuid[])"
    + " AND trust='trusted' ORDER BY checked_at DESC,id LIMIT $3"
)
# Writers of one device take turns, so the limit holds.
_DEVICE = (
    "SELECT 1 FROM public.devices WHERE owner_kind='user' AND owner_id=$1 AND id=$2"
    " AND revoked_at IS NULL FOR NO KEY UPDATE"
)
_SAME_TITLE = (
    "SELECT trust FROM public.device_notes"
    " WHERE owner_id=$1 AND device_id=$2 AND lower(title)=lower($3)"
)
_COUNT = "SELECT count(*) FROM public.device_notes WHERE owner_id=$1 AND device_id=$2"
_INSERT = (
    "INSERT INTO public.device_notes(owner_kind,owner_id,"
    + _COLUMNS
    + ") VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,1,$10,$11) RETURNING "
    + _COLUMNS
)
_REPLACE = (
    "UPDATE public.device_notes SET kind=$4,title=$3,body=$5,author_bot_id=$6,author_name=$7,"
    "checked_at=$8,version=version+1"
    " WHERE owner_id=$1 AND device_id=$2 AND lower(title)=lower($3) AND trust='untrusted'"
    " RETURNING " + _COLUMNS
)
_EDIT = (
    "UPDATE public.device_notes SET kind=$5,title=$6,body=$7,trust='trusted',checked_at=$8,"
    "version=version+1 WHERE owner_id=$1 AND device_id=$2 AND id=$3 AND version=$4"
    " RETURNING " + _COLUMNS
)
_EXISTS = "SELECT 1 FROM public.device_notes WHERE owner_id=$1 AND device_id=$2 AND id=$3"
_REMOVE = "DELETE FROM public.device_notes WHERE owner_id=$1 AND device_id=$2 AND id=$3 RETURNING 1"


def _note(row: asyncpg.Record) -> DeviceNote:
    return DeviceNote(
        row["id"],
        row["device_id"],
        row["kind"],
        row["title"],
        row["body"],
        row["trust"] == "trusted",
        row["author_bot_id"],
        row["author_name"],
        row["version"],
        row["created_at"],
        row["checked_at"],
    )


class PostgresDeviceNoteStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def of_device(self, ctx: TenantContext, device_id: UUID) -> list[DeviceNote]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_note(row) for row in await conn.fetch(_OF_DEVICE, ctx.user_id, device_id)]

    @tenant_query
    async def counts(self, ctx: TenantContext) -> Mapping[UUID, int]:
        async with self._db.tenant_transaction(ctx) as conn:
            return {row["device_id"]: row["n"] for row in await conn.fetch(_COUNTS, ctx.user_id)}

    @tenant_query
    async def confirmed(
        self, ctx: TenantContext, devices: Collection[UUID], *, limit: int = 12
    ) -> list[DeviceNote]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_CONFIRMED, ctx.user_id, list(devices), limit)
        return [_note(row) for row in rows]

    async def _insert(self, conn: Connection, ctx: TenantContext, n: DeviceNote) -> DeviceNote:
        if await conn.fetchval(_COUNT, ctx.user_id, n.device_id) >= MAX_NOTES:
            raise TooManyNotes
        row = await conn.fetchrow(
            _INSERT,
            ctx.user_id,
            n.id,
            n.device_id,
            n.kind,
            n.title,
            n.body,
            "trusted" if n.confirmed else "untrusted",
            n.author_bot_id,
            n.author_name,
            n.created_at,
            n.checked_at,
        )
        assert row is not None
        return _note(row)

    @tenant_query
    async def observe(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        if note.confirmed:
            raise ValueError("A bot cannot confirm its own note")
        n = note
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_DEVICE, ctx.user_id, n.device_id) is None:
                raise NoteMissing
            had = await conn.fetchval(_SAME_TITLE, ctx.user_id, n.device_id, n.title)
            if had == "trusted":
                raise NoteLocked
            if had is None:
                return await self._insert(conn, ctx, n)
            row = await conn.fetchrow(
                _REPLACE,
                ctx.user_id,
                n.device_id,
                n.title,
                n.kind,
                n.body,
                n.author_bot_id,
                n.author_name,
                n.checked_at,
            )
            if row is None:
                raise NoteLocked
            return _note(row)

    @tenant_query
    async def add(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_DEVICE, ctx.user_id, note.device_id) is None:
                raise NoteMissing
            if await conn.fetchval(_SAME_TITLE, ctx.user_id, note.device_id, note.title):
                raise NoteConflict
            return await self._insert(conn, ctx, note)

    @tenant_query
    async def edit(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        n = note
        try:
            async with self._db.tenant_transaction(ctx) as conn:
                row = await conn.fetchrow(
                    _EDIT,
                    ctx.user_id,
                    n.device_id,
                    n.id,
                    n.version,
                    n.kind,
                    n.title,
                    n.body,
                    n.checked_at,
                )
                if row is None:
                    if await conn.fetchval(_EXISTS, ctx.user_id, n.device_id, n.id):
                        raise NoteConflict
                    raise NoteMissing
                return _note(row)
        except asyncpg.UniqueViolationError:
            raise NoteConflict from None

    @tenant_query
    async def remove(self, ctx: TenantContext, device_id: UUID, note_id: UUID) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            return bool(await conn.fetchval(_REMOVE, ctx.user_id, device_id, note_id))
