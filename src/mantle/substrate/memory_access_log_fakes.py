"""The in-memory W-08 ledger applies the same access limits as the PostgreSQL store."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .groups_protocol import GroupRole
from .memory_access_log_protocol import (
    AccessCursor,
    AccessEntry,
    AccessFilter,
    AccessForbidden,
    AccessGroupNotFound,
    validate_page,
)
from .protocol import InvalidUnitOfWork, Owner, UnitOfWork, require_tenant


@dataclass(slots=True)
class _AuditWork:
    store: "InMemoryMemoryAccessLog"
    tenant: TenantContext
    entries: list[AccessEntry] = field(default_factory=list)
    active: bool = True


class InMemoryMemoryAccessLog:
    def __init__(self, group_role: Callable[[UUID, UUID], GroupRole | None] | None = None) -> None:
        self._group_role = group_role
        self._entries: list[AccessEntry] = []

    def _role(self, ctx: TenantContext, owner: Owner) -> GroupRole | None:
        if owner.id in ctx.group_ids and self._group_role is not None:
            return self._group_role(ctx.user_id, owner.id)
        return None

    @asynccontextmanager
    async def unit_of_work(self, ctx: TenantContext) -> AsyncIterator[_AuditWork]:
        work = _AuditWork(self, require_tenant(ctx))
        try:
            yield work
            self._entries.extend(work.entries)
        finally:
            work.active = False

    def _staged(self, ctx: TenantContext, work: UnitOfWork) -> list[AccessEntry]:
        if (
            not isinstance(work, _AuditWork)
            or work.store is not self
            or work.tenant != ctx
            or not work.active
        ):
            raise InvalidUnitOfWork("The unit of work must be active for this store and tenant")
        return work.entries

    async def append(
        self, ctx: TenantContext, entry: AccessEntry, *, work: UnitOfWork | None = None
    ) -> None:
        ctx = require_tenant(ctx)
        owner, actor = entry.owner, entry.actor
        allowed = False
        if owner == Owner.user(ctx.user_id):
            allowed = actor.kind != "member_bot" and (
                actor.belongs_to(ctx.user_id)
                or actor.kind == "system"
                and actor.user_id in (None, ctx.user_id)
            )
        elif owner.kind == "group":
            allowed = self._role(ctx, owner) is not None and actor.belongs_to(ctx.user_id)
        if not allowed:
            raise AccessForbidden
        entries = self._entries if work is None else self._staged(ctx, work)
        entries.append(entry)

    async def page(
        self,
        ctx: TenantContext,
        filters: AccessFilter,
        *,
        before: AccessCursor | None = None,
        limit: int = 101,
        work: UnitOfWork | None = None,
    ) -> list[AccessEntry]:
        ctx = require_tenant(ctx)
        validate_page(filters, before, limit)
        owner = Owner.user(ctx.user_id)
        group_role = None
        if filters.group_id is not None:
            owner = Owner.group(filters.group_id)
            group_role = self._role(ctx, owner)
            if group_role is None:
                raise AccessGroupNotFound
        entries = self._entries if work is None else self._entries + self._staged(ctx, work)
        rows = (
            entry
            for entry in entries
            if entry.owner == owner
            and (group_role in (None, "owner") or entry.actor.belongs_to(ctx.user_id))
            and (filters.actor is None or filters.actor in (entry.actor.id, entry.actor.user_id))
            and (filters.op is None or entry.op == filters.op)
            and (filters.memory_id is None or filters.memory_id in entry.memory_ids)
            and (filters.start is None or entry.at >= filters.start)
            and (filters.end is None or entry.at < filters.end)
            and (before is None or (entry.at, entry.id) < before)
        )
        return sorted(rows, key=lambda entry: (entry.at, entry.id), reverse=True)[:limit]
