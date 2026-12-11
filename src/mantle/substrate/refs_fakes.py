"""In-memory references and pins with the PostgreSQL visibility and write rules."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import Owner, UnitOfWork
from .refs_protocol import (
    MAX_PINS,
    InvalidRef,
    Pin,
    Ref,
    RefDraft,
    RefForbidden,
    RefKind,
    RefNotFound,
    ref_event,
)
from .scopes_fakes import InMemoryScopeStore, readable
from .scopes_protocol import can_write


class InMemoryRefStore:
    def __init__(self, events: InMemoryEventLog, scopes: InMemoryScopeStore) -> None:
        self._events = events
        self._scopes = scopes
        self._refs: dict[UUID, Ref] = {}
        self._pins: dict[tuple[str, UUID], tuple[int, UUID, datetime]] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    async def _writable_scope(self, ctx: TenantContext, scope_id: str) -> Owner:
        scope = await self._scopes.get(ctx, scope_id)
        if scope is None:
            raise RefNotFound
        if not can_write(ctx, scope.owner):
            raise RefForbidden
        return scope.owner

    async def create(
        self,
        ctx: TenantContext,
        draft: RefDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Ref:
        async with self._work(ctx, work) as unit:
            owner = await self._writable_scope(ctx, draft.scope_id)
            ref = Ref(
                draft.id,
                owner,
                draft.scope_id,
                draft.kind,
                draft.target_id,
                dict(draft.snapshot),
                ctx.user_id,
                now,
            )
            self._events._append(unit, ref_event(ctx, ref, "ref.created", source))
            self._refs[ref.id] = ref

            def undo() -> None:
                self._refs.pop(ref.id, None)

            unit.undo.append(undo)
            return ref

    async def get(self, ctx: TenantContext, ref_id: UUID) -> Ref | None:
        ref = self._refs.get(ref_id)
        return ref if ref is not None and readable(ctx, ref.owner) else None

    async def get_many(self, ctx: TenantContext, ref_ids: tuple[UUID, ...]) -> list[Ref]:
        if not 1 <= len(ref_ids) <= 100:
            raise InvalidRef
        found = [ref for ref_id in set(ref_ids) if (ref := await self.get(ctx, ref_id))]
        return sorted(found, key=lambda ref: ref.id)

    async def backlinks(
        self, ctx: TenantContext, kind: RefKind, target_id: str, *, limit: int = 50
    ) -> list[Ref]:
        if not 1 <= limit <= 200:
            raise InvalidRef
        found = [
            ref
            for ref in self._refs.values()
            if ref.kind == kind and ref.target_id == target_id and readable(ctx, ref.owner)
        ]
        found.sort(key=lambda ref: (ref.created_at, ref.id), reverse=True)
        return found[:limit]

    async def pin(
        self,
        ctx: TenantContext,
        scope_id: str,
        ref_id: UUID,
        position: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Pin:
        if not 0 <= position <= 999:
            raise InvalidRef
        async with self._work(ctx, work) as unit:
            owner = await self._writable_scope(ctx, scope_id)
            ref = self._refs.get(ref_id)
            if ref is None or ref.owner != owner:
                raise RefNotFound
            key = (scope_id, ref_id)
            previous = self._pins.get(key)
            if previous is None:
                if sum(1 for scope, _ in self._pins if scope == scope_id) >= MAX_PINS:
                    raise InvalidRef
                self._events._append(unit, ref_event(ctx, ref, "ref.pinned", source))
                entry = (position, ctx.user_id, now)
            else:
                entry = (position, previous[1], previous[2])
            self._pins[key] = entry

            def undo() -> None:
                if previous is None:
                    self._pins.pop(key, None)
                else:
                    self._pins[key] = previous

            unit.undo.append(undo)
            return Pin(ref, *entry)

    async def unpin(
        self,
        ctx: TenantContext,
        scope_id: str,
        ref_id: UUID,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> None:
        async with self._work(ctx, work) as unit:
            await self._writable_scope(ctx, scope_id)
            key = (scope_id, ref_id)
            if key not in self._pins:
                raise RefNotFound
            self._events._append(unit, ref_event(ctx, self._refs[ref_id], "ref.unpinned", source))
            previous = self._pins.pop(key)

            def undo() -> None:
                self._pins[key] = previous

            unit.undo.append(undo)

    async def pins(self, ctx: TenantContext, scope_id: str) -> list[Pin]:
        if await self._scopes.get(ctx, scope_id) is None:
            raise RefNotFound
        found = [
            Pin(self._refs[ref_id], *entry)
            for (scope, ref_id), entry in self._pins.items()
            if scope == scope_id
        ]
        return sorted(found, key=lambda pin: (pin.position, pin.created_at, pin.ref.id))
