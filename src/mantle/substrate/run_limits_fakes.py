"""In-memory run limits with the same behaviour as the PostgreSQL store."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .run_limits_protocol import RunLimits, RunLimitsConflict


class InMemoryRunLimitStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, RunLimits] = {}

    async def get(self, ctx: TenantContext, *, work: UnitOfWork | None = None) -> RunLimits:
        return self.rows.get(ctx.user_id, RunLimits())

    async def save(self, ctx: TenantContext, limits: RunLimits, now: datetime) -> RunLimits:
        if (await self.get(ctx)).version != limits.version:
            raise RunLimitsConflict
        self.rows[ctx.user_id] = replace(limits, version=limits.version + 1)
        return self.rows[ctx.user_id]
