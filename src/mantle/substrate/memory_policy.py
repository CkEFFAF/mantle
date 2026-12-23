"""Versioned preferences and per-tenant locks for automatic memory work."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .nightly_protocol import MaintenanceHour
from .protocol import UnitOfWork
from .registry import tenant_query


class MemoryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    automatic_extraction: StrictBool
    maintenance_hour: MaintenanceHour
    decay_observations: StrictBool
    audit_retention_days: Literal[180, 365] = 180
    version: Annotated[int, Field(strict=True, ge=0, lt=2147483647)]


_DEFAULT = MemoryPolicy(
    automatic_extraction=True, maintenance_hour=3, decay_observations=False, version=0
)
_GET = """
    SELECT automatic_extraction,maintenance_hour,decay_observations,audit_retention_days,version
    FROM public.memory_policies WHERE owner_id=$1 AND owner_kind='user'
"""
_LOCK_WORK = "SELECT pg_advisory_xact_lock_shared(hashtextextended('memory-policy:' || $1::text,0))"
_LOCK_CHANGE = "SELECT pg_advisory_xact_lock(hashtextextended('memory-policy:' || $1::text,0))"


class StaleMemoryPolicy(Exception):
    """A different request already changed this policy."""


async def _read_policy(conn: Connection, user: UUID) -> MemoryPolicy:
    row = await conn.fetchrow(_GET, user)
    return _DEFAULT if row is None else MemoryPolicy.model_validate(dict(row))


async def policy_for_work(conn: Connection, user: UUID) -> MemoryPolicy:
    # Lock missing rows too, so the first policy write cannot race automatic work.
    await conn.execute(_LOCK_WORK, str(user))
    return await _read_policy(conn, user)


class PostgresMemoryPolicyStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def get(self, ctx: TenantContext) -> MemoryPolicy:
        async with self._database.tenant_transaction(ctx) as conn:
            return await _read_policy(conn, ctx.user_id)

    @tenant_query
    async def save(
        self, ctx: TenantContext, policy: MemoryPolicy, *, work: UnitOfWork | None = None
    ) -> MemoryPolicy:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            await conn.execute(_LOCK_CHANGE, str(ctx.user_id))
            current = await _read_policy(conn, ctx.user_id)
            if current.version != policy.version:
                raise StaleMemoryPolicy
            await conn.execute(
                """
                INSERT INTO public.memory_policies
                  (owner_kind,owner_id,automatic_extraction,maintenance_hour,decay_observations,
                   audit_retention_days,version)
                VALUES ('user',$1,$2,$3,$4,$5,1)
                ON CONFLICT (owner_id,owner_kind) DO UPDATE SET
                  automatic_extraction=EXCLUDED.automatic_extraction,
                  maintenance_hour=EXCLUDED.maintenance_hour,
                  decay_observations=EXCLUDED.decay_observations,
                  audit_retention_days=EXCLUDED.audit_retention_days,
                  version=memory_policies.version+1
                """,
                ctx.user_id,
                policy.automatic_extraction,
                policy.maintenance_hour,
                policy.decay_observations,
                policy.audit_retention_days,
            )
            return policy.model_copy(update={"version": policy.version + 1})
