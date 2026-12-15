"""PostgreSQL records under the tenant policies, with versions and links."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust, derive

from .actions import bot_origin, record_action
from .database import Connection, Database
from .events import PostgresEventLog
from .protocol import Owner, OwnerKind, UnitOfWork
from .records_protocol import (
    PROJECT_TYPE,
    REL,
    InvalidRecord,
    Record,
    RecordConflict,
    RecordDraft,
    RecordForbidden,
    RecordLink,
    RecordNotFound,
    RecordQuery,
    RecordVersion,
    Trust,
    actor_json,
    jsonpath_filter,
    record_event,
    validate_body,
    validate_registered_body,
)
from .registry import tenant_query
from .scopes_protocol import can_write

_SCOPE = "SELECT owner_kind, owner_id, kind, status FROM public.scopes WHERE id = $1"
_SCHEMA = "SELECT json_schema, scope_kinds FROM admin.record_schema($1, $2)"
_SCHEMAS = """
    SELECT DISTINCT ON (type) type, version, json_schema
    FROM admin.list_record_schemas()
    ORDER BY type, version DESC
"""
_PROJECT = "SELECT * FROM public.records WHERE scope_id = $1 AND type = 'project'"
_INSERT = """
    INSERT INTO public.records (
      id, owner_kind, owner_id, scope_id, type, schema_version, title, body, trust,
      provenance, created_by, updated_by, created_at, updated_at
    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $11, $12, $12)
    ON CONFLICT DO NOTHING
    RETURNING *
"""
_INSERT_VERSION = """
    INSERT INTO public.record_versions
      (owner_kind, owner_id, record_id, version, title, body, actor, created_at, trust, provenance)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
"""
_GET = "SELECT * FROM public.records WHERE id = $1"
_GET_FOR_UPDATE = "SELECT * FROM public.records WHERE id = $1 FOR UPDATE"
_UPDATE = """
    UPDATE public.records
    SET title = $2, body = $3, schema_version = $4, version = version + 1,
        updated_by = $5, updated_at = $6,
        trust = COALESCE($8::public.trust_level, trust),
        provenance = COALESCE($9::jsonb, provenance)
    WHERE id = $1 AND version = $7
    RETURNING *
"""
_DELETE = "DELETE FROM public.records WHERE id = $1"
_QUERY = """
    SELECT * FROM public.records
    WHERE (scope_id = $1 OR ($2 AND starts_with(scope_id, $1 || '/')))
      AND (cardinality($3::text[]) = 0 OR type = ANY($3::text[]))
      AND ($4::text IS NULL OR body @@ $4::text::jsonpath)
      AND ($5::timestamptz IS NULL OR (updated_at, id) < ($5::timestamptz, $6::uuid))
      AND ($8::text IS NULL OR search @@ public.mantle_search_query($8))
    ORDER BY updated_at DESC, id DESC
    LIMIT $7
"""
_SEARCH = """
    SELECT * FROM public.records
    WHERE search @@ public.mantle_search_query($1)
    ORDER BY pg_catalog.ts_rank_cd(search, public.mantle_search_query($1)) DESC,
             updated_at DESC, id DESC
    LIMIT $2
"""
_HISTORY = """
    SELECT version, title, body, actor, created_at, trust, provenance FROM public.record_versions
    WHERE record_id = $1 ORDER BY version DESC LIMIT $2
"""
_LINK = """
    INSERT INTO public.record_links (owner_kind, owner_id, src_id, rel, dst_id, created_at)
    VALUES ($1, $2, $3, $4, $5, $6)
    ON CONFLICT DO NOTHING
    RETURNING created_at
"""
_EXISTING_LINK = """
    SELECT created_at FROM public.record_links WHERE src_id = $1 AND rel = $2 AND dst_id = $3
"""
_UNLINK = "DELETE FROM public.record_links WHERE src_id = $1 AND rel = $2 AND dst_id = $3"
_LINKS = """
    SELECT src_id, rel, dst_id, created_at FROM public.record_links
    WHERE src_id = $1 OR dst_id = $1
    ORDER BY created_at, src_id, rel, dst_id
    LIMIT 500
"""


def _json(value: object) -> JsonObject:
    return cast(JsonObject, json.loads(value) if isinstance(value, str) else value)


def _record(row: asyncpg.Record) -> Record:
    return Record(
        id=row["id"],
        owner=Owner(cast(OwnerKind, row["owner_kind"]), row["owner_id"]),
        scope_id=row["scope_id"],
        type=row["type"],
        schema_version=row["schema_version"],
        title=row["title"],
        body=_json(row["body"]),
        trust=cast(Trust, row["trust"]),
        provenance=_json(row["provenance"]),
        version=row["version"],
        created_by=_json(row["created_by"]),
        updated_by=_json(row["updated_by"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _validate_schema(
    conn: Connection, record_type: str, version: int, scope_kind: str, body: JsonObject
) -> None:
    schema = await conn.fetchrow(_SCHEMA, record_type, version)
    if schema is None or scope_kind not in schema["scope_kinds"]:
        raise InvalidRecord
    validate_registered_body(_json(schema["json_schema"]), body)


class PostgresRecordStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    async def schemas(self) -> dict[str, JsonObject]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(_SCHEMAS)
        return {
            row["type"]: {"version": row["version"], "schema": _json(row["json_schema"])}
            for row in rows
        }

    async def _project(self, ctx: TenantContext, scope_id: str, work: UnitOfWork) -> Record:
        async with self._database.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self._database, ctx).fetchrow(_PROJECT, scope_id)
            if row is None:
                raise RecordNotFound
            return _record(row)

    @staticmethod
    async def _writable(conn: Connection, ctx: TenantContext, record_id: UUID) -> Record:
        row = await conn.fetchrow(_GET, record_id)
        if row is None:
            raise RecordNotFound
        record = _record(row)
        if not can_write(ctx, record.owner):
            raise RecordForbidden
        locked = await conn.fetchrow(_GET_FOR_UPDATE, record_id)
        if locked is None:
            raise RecordNotFound
        return _record(locked)

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        draft: RecordDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Record:
        version, title, body = validate_body(draft.type, draft.body)
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            scope = await conn.fetchrow(_SCOPE, draft.scope_id)
            if scope is None:
                raise RecordNotFound
            owner = Owner(cast(OwnerKind, scope["owner_kind"]), scope["owner_id"])
            if not can_write(ctx, owner):
                raise RecordForbidden
            if scope["status"] != "active":
                raise InvalidRecord
            await _validate_schema(conn, draft.type, version, scope["kind"], body)
            actor = actor_json(ctx)
            row = await conn.fetchrow(
                _INSERT,
                draft.id,
                owner.kind,
                owner.id,
                draft.scope_id,
                draft.type,
                version,
                title,
                body,
                draft.trust,
                draft.provenance or {},
                actor,
                now,
            )
            if row is None:
                raise InvalidRecord
            record = _record(row)
            await conn.execute(
                _INSERT_VERSION,
                owner.kind,
                owner.id,
                record.id,
                1,
                title,
                body,
                actor,
                now,
                record.trust,
                record.provenance,
            )
            await self._events.append(ctx, record_event(ctx, record, "record.created"), uow=unit)
            return record

    @tenant_query
    async def get(
        self, ctx: TenantContext, record_id: UUID, *, work: UnitOfWork | None = None
    ) -> Record | None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_GET, record_id)
        return None if row is None else _record(row)

    @tenant_query
    async def query(self, ctx: TenantContext, query: RecordQuery) -> list[Record]:
        if not 1 <= query.limit <= 201:
            raise InvalidRecord
        before_at, before_id = query.before if query.before is not None else (None, None)
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_SCOPE, query.scope_id) is None:
                raise RecordNotFound
            try:
                rows = await conn.fetch(
                    _QUERY,
                    query.scope_id,
                    query.descendants,
                    list(query.types),
                    jsonpath_filter(query.where),
                    before_at,
                    before_id,
                    query.limit,
                    query.text,
                )
            except (asyncpg.DataError, asyncpg.PostgresSyntaxError):
                raise InvalidRecord from None
        return [_record(row) for row in rows]

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        record_id: UUID,
        body: JsonObject,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        trust: Trust | None = None,
        provenance: JsonObject | None = None,
    ) -> Record:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            current = await self._writable(conn, ctx, record_id)
            if current.version != expected_version:
                raise RecordConflict(current.version)
            schema_version, title, normalized = validate_body(current.type, body)
            scope = await conn.fetchrow(_SCOPE, current.scope_id)
            if scope is None:
                raise RecordNotFound
            await _validate_schema(conn, current.type, schema_version, scope["kind"], normalized)
            actor = actor_json(ctx)
            if trust is not None:
                trust = derive(
                    (trust, content_trust(current.trust, current.provenance, reader=ctx.user_id))
                )
            row = await conn.fetchrow(
                _UPDATE,
                record_id,
                title,
                normalized,
                schema_version,
                actor,
                now,
                expected_version,
                trust,
                provenance,
            )
            assert row is not None
            record = _record(row)
            await conn.execute(
                _INSERT_VERSION,
                record.owner.kind,
                record.owner.id,
                record.id,
                record.version,
                title,
                normalized,
                actor,
                now,
                record.trust,
                record.provenance,
            )
            # A project mirrors its scope and cannot be edited independently.
            if record.type != PROJECT_TYPE:
                bot, run = bot_origin(provenance)
                await record_action(
                    self._database,
                    conn,
                    ctx,
                    "record.update",
                    record.id,
                    record.scope_id,
                    now,
                    owner=record.owner.id,
                    before=current.version,
                    after=record.version,
                    inverse={},
                    actor="bot" if bot else "user",
                    bot_id=bot,
                    run_id=run,
                )
            await self._events.append(ctx, record_event(ctx, record, "record.updated"), uow=unit)
            return record

    @tenant_query
    async def delete(
        self, ctx: TenantContext, record_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            record = await self._writable(conn, ctx, record_id)
            if record.type == PROJECT_TYPE:
                raise RecordForbidden
            await conn.execute(_DELETE, record_id)
            await self._events.append(ctx, record_event(ctx, record, "record.deleted"), uow=unit)

    @tenant_query
    async def history(
        self, ctx: TenantContext, record_id: UUID, *, limit: int = 50
    ) -> list[RecordVersion]:
        if not 1 <= limit <= 200:
            raise InvalidRecord
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_GET, record_id) is None:
                raise RecordNotFound
            rows = await conn.fetch(_HISTORY, record_id, limit)
        return [
            RecordVersion(
                row["version"],
                row["title"],
                _json(row["body"]),
                _json(row["actor"]),
                row["created_at"],
                row["trust"],
                _json(row["provenance"]),
            )
            for row in rows
        ]

    @tenant_query
    async def link(
        self,
        ctx: TenantContext,
        src_id: UUID,
        rel: str,
        dst_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> RecordLink:
        if REL.fullmatch(rel) is None or src_id == dst_id:
            raise InvalidRecord
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            source = await self._writable(conn, ctx, src_id)
            target = await conn.fetchrow(_GET, dst_id)
            if target is None or _record(target).owner != source.owner:
                raise RecordNotFound
            created = await conn.fetchval(
                _LINK, source.owner.kind, source.owner.id, src_id, rel, dst_id, now
            )
            if created is None:
                return RecordLink(
                    src_id, rel, dst_id, await conn.fetchval(_EXISTING_LINK, src_id, rel, dst_id)
                )
            await self._events.append(
                ctx,
                record_event(ctx, source, "record.linked", rel=rel, target_id=str(dst_id)),
                uow=unit,
            )
            return RecordLink(src_id, rel, dst_id, created)

    @tenant_query
    async def unlink(
        self,
        ctx: TenantContext,
        src_id: UUID,
        rel: str,
        dst_id: UUID,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        if REL.fullmatch(rel) is None:
            raise InvalidRecord
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            source = await self._writable(conn, ctx, src_id)
            if await conn.execute(_UNLINK, src_id, rel, dst_id) == "DELETE 0":
                raise RecordNotFound
            await self._events.append(
                ctx,
                record_event(ctx, source, "record.unlinked", rel=rel, target_id=str(dst_id)),
                uow=unit,
            )

    @tenant_query
    async def links(self, ctx: TenantContext, record_id: UUID) -> list[RecordLink]:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_GET, record_id) is None:
                raise RecordNotFound
            rows = await conn.fetch(_LINKS, record_id)
        return [RecordLink(r["src_id"], r["rel"], r["dst_id"], r["created_at"]) for r in rows]

    @tenant_query
    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Record]:
        if not text.strip() or len(text) > 500 or not 1 <= limit <= 100:
            raise InvalidRecord
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SEARCH, text, limit)
        return [_record(row) for row in rows]
