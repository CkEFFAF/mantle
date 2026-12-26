"""PostgreSQL store for the owner's run limits (0116). An unset one follows the default."""

from datetime import datetime

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .protocol import UnitOfWork
from .registry import tenant_query
from .run_limits_protocol import RANGES, RunLimits, RunLimitsConflict

_COLUMNS = "steps,tool_failures,agent_minutes,agent_requests,handoffs,wakes,version"
_GET = "SELECT " + _COLUMNS + " FROM public.run_limits WHERE owner_id=$1"
_ADD = (
    """
    INSERT INTO public.run_limits (owner_kind,owner_id,steps,tool_failures,agent_minutes,
        agent_requests,handoffs,wakes,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8)
    ON CONFLICT (owner_id,owner_kind) DO NOTHING RETURNING """
    + _COLUMNS
)
_CHANGE = (
    """
    UPDATE public.run_limits SET steps=$2,tool_failures=$3,agent_minutes=$4,agent_requests=$5,
        handoffs=$6,wakes=$7,updated_at=$8,version=version+1
    WHERE owner_id=$1 AND version=$9 RETURNING """
    + _COLUMNS
)


def _limits(row: asyncpg.Record) -> RunLimits:
    return RunLimits(**{name: value for name, value in row.items() if value is not None})


class PostgresRunLimitStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def get(self, ctx: TenantContext, *, work: UnitOfWork | None = None) -> RunLimits:
        async with self._db.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self._db, ctx).fetchrow(_GET, ctx.user_id)
        return RunLimits() if row is None else _limits(row)

    @tenant_query
    async def save(self, ctx: TenantContext, limits: RunLimits, now: datetime) -> RunLimits:
        values = [
            None if (value := getattr(limits, name)) == span.default else value
            for name, span in RANGES.items()
        ]
        async with self._db.tenant_transaction(ctx) as conn:
            row = (
                await conn.fetchrow(_CHANGE, ctx.user_id, *values, now, limits.version)
                if limits.version
                else await conn.fetchrow(_ADD, ctx.user_id, *values, now)
            )
        if row is None:
            raise RunLimitsConflict
        return _limits(row)
