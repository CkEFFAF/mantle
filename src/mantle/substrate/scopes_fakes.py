"""In-memory scope tree with the PostgreSQL visibility and write rules."""

import json
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource, origin

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import Owner, UnitOfWork, validate_scope_limit
from .records_fakes import InMemoryRecordStore
from .records_protocol import PROJECT_TYPE, RecordDraft, project_body
from .scopes_protocol import (
    MAX_SETTINGS_BYTES,
    ChildKind,
    InvalidScope,
    Scope,
    ScopeChanges,
    ScopeExists,
    ScopeForbidden,
    ScopeNotFound,
    can_read,
    can_write,
    child_id,
    scope_event,
    user_root,
)

readable = can_read


class InMemoryScopeStore:
    def __init__(
        self, events: InMemoryEventLog, seed: Iterable[Scope] = (), *, ids: IdSource | None = None
    ) -> None:
        self._events = events
        self._ids = ids if ids is not None else UUID7Source()
        self._scopes = {scope.id: scope for scope in seed}
        self.records = InMemoryRecordStore(events, self)

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _ensure_root(self, ctx: TenantContext, now: datetime) -> None:
        root = user_root(ctx.user_id)
        if root not in self._scopes:
            self._scopes[root] = Scope(
                root, Owner.user(ctx.user_id), "user", None, None, "active", {}, now, now
            )

    def _visible(self, ctx: TenantContext, scope_id: str) -> Scope:
        scope = self._scopes.get(scope_id)
        if scope is None or not readable(ctx, scope.owner):
            raise ScopeNotFound
        return scope

    async def roots(self, ctx: TenantContext, now: datetime) -> list[Scope]:
        self._ensure_root(ctx, now)
        found = [
            scope
            for scope in self._scopes.values()
            if scope.parent_id is None and readable(ctx, scope.owner)
        ]
        return sorted(found, key=lambda scope: scope.id)[:201]

    async def get(self, ctx: TenantContext, scope_id: str) -> Scope | None:
        try:
            return self._visible(ctx, scope_id)
        except ScopeNotFound:
            return None

    async def children(
        self, ctx: TenantContext, parent_id: str, *, after: str | None = None, limit: int = 50
    ) -> list[Scope]:
        validate_scope_limit(limit)
        self._visible(ctx, parent_id)
        found = [
            scope
            for scope in self._scopes.values()
            if scope.parent_id == parent_id and scope.id > (after or "")
        ]
        return sorted(found, key=lambda scope: scope.id)[:limit]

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
        async with self._work(ctx, work) as unit:
            if parent_id == user_root(ctx.user_id):
                self._ensure_root(ctx, now)
            parent = self._visible(ctx, parent_id)
            if not can_write(ctx, parent.owner):
                raise ScopeForbidden
            scope_id = child_id(parent, kind, slug)
            if scope_id in self._scopes:
                raise ScopeExists
            scope = Scope(scope_id, parent.owner, kind, parent.id, title, "active", {}, now, now)
            self._scopes[scope_id] = scope

            def undo() -> None:
                self._scopes.pop(scope_id, None)

            unit.undo.append(undo)
            if scope.kind == "project":
                trust, provenance = source or ("trusted", origin("user", f"user:{ctx.user_id}"))
                await self.records.create(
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
            self._events._append(unit, scope_event(ctx, scope, "scope.created", source))
            return scope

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
        async with self._work(ctx, work) as unit:
            current = self._visible(ctx, scope_id)
            if not can_write(ctx, current.owner):
                raise ScopeForbidden
            if changes.status is not None and current.parent_id is None:
                raise InvalidScope
            settings = current.settings if changes.settings is None else changes.settings
            if len(json.dumps(settings, separators=(",", ":")).encode()) > MAX_SETTINGS_BYTES:
                raise InvalidScope
            scope = replace(
                current,
                title=current.title if changes.title is None else changes.title,
                status=current.status if changes.status is None else changes.status,
                settings=settings,
                updated_at=now,
            )
            self._scopes[scope_id] = scope

            def undo() -> None:
                self._scopes[scope_id] = current

            unit.undo.append(undo)
            if (
                scope.kind == "project"
                and scope.parent_id is not None
                and (scope.title, scope.status) != (current.title, current.status)
            ):
                project = self.records._project(ctx, scope.id)
                body = project_body(scope.id, scope.title, scope.status)
                trust, provenance = source or ("trusted", origin("user", f"user:{ctx.user_id}"))
                await self.records.update(
                    ctx,
                    project.id,
                    body,
                    project.version,
                    now,
                    work=unit,
                    trust=trust,
                    provenance=provenance,
                )
            self._events._append(unit, scope_event(ctx, scope, "scope.updated", source))
            return scope
