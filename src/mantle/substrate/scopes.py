"""PostgreSQL scope tree under the tenant policies."""

import json
from datetime import datetime
from typing import cast

import asyncpg

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource, origin

from .database import Connection, Database
from .events import PostgresEventLog
from .learning_knowledge import lock_graph, sync_knowledge
from .protocol import Owner, OwnerKind, UnitOfWork, validate_scope_limit
from .records import PostgresRecordStore
from .records_protocol import PROJECT_TYPE, RecordDraft, project_body
from .registry import tenant_query
from .scopes_protocol import (
    MAX_SETTINGS_BYTES,
    ChildKind,
    InvalidScope,
    Scope,
    ScopeChanges,
    ScopeExists,
    ScopeForbidden,
    ScopeNotFound,
    ScopeStatus,
    can_write,
    child_id,
    scope_event,
    user_root,
)

_ENSURE_ROOT = """
    INSERT INTO public.scopes (id, owner_kind, owner_id, kind, created_at, updated_at)
    VALUES ($1, 'user', $2, 'user', $3, $3)
    ON CONFLICT (id) DO NOTHING
"""
_ROOTS = """
    SELECT id, owner_kind, owner_id, kind, parent_id, title, status, settings, created_at, updated_at
    FROM public.scopes WHERE parent_id IS NULL ORDER BY id LIMIT 201
"""
_GET = """
    SELECT id, owner_kind, owner_id, kind, parent_id, title, status, settings, created_at, updated_at
    FROM public.scopes WHERE id = $1
"""
_GET_FOR_UPDATE = """
    SELECT id, owner_kind, owner_id, kind, parent_id, title, status, settings, created_at, updated_at
    FROM public.scopes WHERE id = $1 FOR UPDATE
"""
_CHILDREN = """
    SELECT id, owner_kind, owner_id, kind, parent_id, title, status, settings, created_at, updated_at
    FROM public.scopes WHERE parent_id = $1 AND id > $2 ORDER BY id LIMIT $3
"""
_INSERT = """
    INSERT INTO public.scopes
      (id, owner_kind, owner_id, kind, parent_id, title, created_at, updated_at)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $7)
    RETURNING id, owner_kind, owner_id, kind, parent_id, title, status, settings, created_at, updated_at
"""
_UPDATE = """
    UPDATE public.scopes SET title = $2, status = $3, settings = $4, updated_at = $5
    WHERE id = $1
    RETURNING id, owner_kind, owner_id, kind, parent_id, title, status, settings, created_at, updated_at
"""


def _scope(row: asyncpg.Record) -> Scope:
    settings = row["settings"]
    if isinstance(settings, str):
        settings = json.loads(settings)
    return Scope(
        id=row["id"],
        owner=Owner(cast(OwnerKind, row["owner_kind"]), row["owner_id"]),
        kind=row["kind"],
        parent_id=row["parent_id"],
        title=row["title"],
        status=cast(ScopeStatus, row["status"]),
        settings=cast(JsonObject, settings),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _settings_size(settings: JsonObject) -> None:
    if len(json.dumps(settings, separators=(",", ":")).encode()) > MAX_SETTINGS_BYTES:
        raise InvalidScope


class PostgresScopeStore:
    def __init__(
        self, database: Database, events: PostgresEventLog, ids: IdSource | None = None
    ) -> None:
        self._database = database
        self._events = events
        self._ids = ids if ids is not None else UUID7Source()
        self._records = PostgresRecordStore(database, events)

    @staticmethod
    async def _visible(conn: Connection, scope_id: str, *, lock: bool = False) -> Scope:
        row = await conn.fetchrow(_GET_FOR_UPDATE if lock else _GET, scope_id)
        if row is None:
            raise ScopeNotFound
        return _scope(row)

    @tenant_query
    async def roots(self, ctx: TenantContext, now: datetime) -> list[Scope]:
        async with self._database.tenant_transaction(ctx) as conn:
            await conn.execute(_ENSURE_ROOT, user_root(ctx.user_id), ctx.user_id, now)
            rows = await conn.fetch(_ROOTS)
        return [_scope(row) for row in rows]

    @tenant_query
    async def get(self, ctx: TenantContext, scope_id: str) -> Scope | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, scope_id)
        return None if row is None else _scope(row)

    @tenant_query
    async def children(
        self, ctx: TenantContext, parent_id: str, *, after: str | None = None, limit: int = 50
    ) -> list[Scope]:
        validate_scope_limit(limit)
        async with self._database.tenant_transaction(ctx) as conn:
            await self._visible(conn, parent_id)
            rows = await conn.fetch(_CHILDREN, parent_id, after or "", limit)
        return [_scope(row) for row in rows]

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        parent_id: str,
        kind: ChildKind,
        slug: str,
        title: str | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Scope:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            if parent_id == user_root(ctx.user_id):
                await conn.execute(_ENSURE_ROOT, parent_id, ctx.user_id, now)
            # FOR UPDATE also applies the update policy, so check visibility first.
            if not can_write(ctx, (await self._visible(conn, parent_id)).owner):
                raise ScopeForbidden
            parent = await self._visible(conn, parent_id, lock=True)
            scope_id = child_id(parent, kind, slug)
            try:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        _INSERT,
                        scope_id,
                        parent.owner.kind,
                        parent.owner.id,
                        kind,
                        parent.id,
                        title,
                        now,
                    )
            except asyncpg.UniqueViolationError:
                raise ScopeExists from None
            assert row is not None
            scope = _scope(row)
            if scope.id == f"user:{ctx.user_id}/domain:learning/project:hub":
                # The owner may already have joined points before bootstrap.
                await lock_graph(conn, ctx.user_id)
                await sync_knowledge(conn, ctx.user_id, self._ids, now)
            if scope.kind == "project":
                trust, provenance = source or ("trusted", origin("user", f"user:{ctx.user_id}"))
                await self._records.create(
                    ctx,
                    RecordDraft(
                        self._ids(),
                        scope.id,
                        PROJECT_TYPE,
                        project_body(scope.id, scope.title, scope.status),
                        trust=trust,
                        provenance=provenance,
                    ),
                    now,
                    work=unit,
                )
            await self._events.append(
                ctx, scope_event(ctx, scope, "scope.created", source), uow=unit
            )
            return scope

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        scope_id: str,
        changes: ScopeChanges,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Scope:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            if not can_write(ctx, (await self._visible(conn, scope_id)).owner):
                raise ScopeForbidden
            current = await self._visible(conn, scope_id, lock=True)
            if changes.status is not None and current.parent_id is None:
                raise InvalidScope
            settings = current.settings if changes.settings is None else changes.settings
            _settings_size(settings)
            row = await conn.fetchrow(
                _UPDATE,
                scope_id,
                current.title if changes.title is None else changes.title,
                current.status if changes.status is None else changes.status,
                settings,
                now,
            )
            assert row is not None
            scope = _scope(row)
            if (
                scope.kind == "project"
                and scope.parent_id is not None
                and (scope.title, scope.status) != (current.title, current.status)
            ):
                project = await self._records._project(ctx, scope.id, unit)
                body = project_body(scope.id, scope.title, scope.status)
                trust, provenance = source or ("trusted", origin("user", f"user:{ctx.user_id}"))
                await self._records.update(
                    ctx,
                    project.id,
                    body,
                    project.version,
                    now,
                    work=unit,
                    trust=trust,
                    provenance=provenance,
                )
            await self._events.append(
                ctx, scope_event(ctx, scope, "scope.updated", source), uow=unit
            )
            return scope
