"""PostgreSQL routing profiles."""

import json
from datetime import datetime
from typing import cast

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .routing_protocol import ProfileConflict, ProfileNotFound, RoutingProfile

_LIST = """
    SELECT profile, bindings, version, updated_at FROM public.routing_profiles ORDER BY profile
"""
_CREATE = """
    INSERT INTO public.routing_profiles (owner_kind, owner_id, profile, bindings, updated_at)
    VALUES ('user', $1, $2, $3, $4)
    ON CONFLICT (owner_id, profile) DO NOTHING
    RETURNING profile, bindings, version, updated_at
"""
_REPLACE = """
    UPDATE public.routing_profiles SET bindings = $2, version = version + 1, updated_at = $4
    WHERE profile = $1 AND version = $3
    RETURNING profile, bindings, version, updated_at
"""
_VERSION = "SELECT version FROM public.routing_profiles WHERE profile = $1"
_DELETE = "DELETE FROM public.routing_profiles WHERE profile = $1 RETURNING profile"


def _profile(row: asyncpg.Record) -> RoutingProfile:
    raw = row["bindings"]
    bindings = json.loads(raw) if isinstance(raw, str) else raw
    return RoutingProfile(
        row["profile"], cast(list[JsonObject], bindings), row["version"], row["updated_at"]
    )


class PostgresRoutingStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def profiles(self, ctx: TenantContext) -> list[RoutingProfile]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_profile(row) for row in await conn.fetch(_LIST)]

    @tenant_query
    async def put(
        self,
        ctx: TenantContext,
        profile: str,
        bindings: list[JsonObject],
        expected_version: int | None,
        now: datetime,
    ) -> RoutingProfile:
        async with self._database.tenant_transaction(ctx) as conn:
            if expected_version is None:
                row = await conn.fetchrow(_CREATE, ctx.user_id, profile, bindings, now)
            else:
                row = await conn.fetchrow(_REPLACE, profile, bindings, expected_version, now)
            if row is None:
                raise ProfileConflict(await conn.fetchval(_VERSION, profile))
            return _profile(row)

    @tenant_query
    async def delete(self, ctx: TenantContext, profile: str) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_DELETE, profile) is None:
                raise ProfileNotFound
