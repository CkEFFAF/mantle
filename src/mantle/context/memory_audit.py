"""Query and export the metadata ledger for memory access."""

import csv
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from datetime import timedelta
from io import StringIO

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.memory_access_log_protocol import (
    RETENTION_DAYS,
    AccessActor,
    AccessCursor,
    AccessEntry,
    AccessFilter,
    MemoryAccessLog,
)
from mantle.substrate.protocol import Owner, UnitOfWork

type _Transaction = Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]


@dataclass(frozen=True, slots=True)
class MemoryAccessAuditPage:
    items: list[AccessEntry]
    next_cursor: str | None
    retention_days: int = RETENTION_DAYS


@dataclass(frozen=True, slots=True)
class MemoryAccessAuditExport:
    csv: str
    next_cursor: str | None


class MemoryAccessAudit:
    def __init__(
        self,
        store: MemoryAccessLog,
        transaction: _Transaction,
        clock: Clock,
        ids: IdSource,
    ) -> None:
        self._store = store
        self._transaction = transaction
        self._clock = clock
        self._ids = ids

    def _within_retention(self, filters: AccessFilter) -> AccessFilter:
        now = self._clock.now()
        earliest = now - timedelta(days=RETENTION_DAYS)
        until = now + timedelta(microseconds=1)
        return replace(
            filters,
            start=max(filters.start or earliest, earliest),
            end=min(filters.end or until, until),
        )

    async def page(
        self,
        ctx: TenantContext,
        filters: AccessFilter,
        before: AccessCursor | None,
        limit: int,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryAccessAuditPage:
        rows = await self._store.page(
            ctx, self._within_retention(filters), before=before, limit=limit + 1, work=work
        )
        cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            cursor = f"{last.at.isoformat()}|access:{last.id}"
        return MemoryAccessAuditPage(rows[:limit], cursor)

    async def export(
        self, ctx: TenantContext, filters: AccessFilter, before: AccessCursor | None, limit: int
    ) -> MemoryAccessAuditExport:
        async with self._transaction(ctx) as work:
            page = await self.page(ctx, filters, before, limit, work=work)
            output = StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(("id", "at", "op", "decision"))
            writer.writerows(
                (row.id, row.at.isoformat(), row.op, row.decision) for row in page.items
            )
            await self._store.append(
                ctx,
                AccessEntry(
                    id=self._ids(),
                    owner=Owner.user(ctx.user_id),
                    at=self._clock.now(),
                    actor=AccessActor("user", ctx.user_id),
                    op="export",
                    reason="audit_export",
                ),
                work=work,
            )
        return MemoryAccessAuditExport(output.getvalue(), page.next_cursor)
