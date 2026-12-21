"""Structured run result store (0087). Fixed statements only."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .research_results_protocol import Result, ResultNotFound, check_result, describe

_C = "id,scope_id,run_id,key,kind,at,payload,created_at"
_ADD = (
    "INSERT INTO public.research_results(owner_kind,owner_id,id,scope_id,run_id,key,kind,at,step,payload,created_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING " + _C
)
_FOR = (
    "SELECT " + _C + " FROM public.research_results WHERE owner_id=$1 AND scope_id=$2"
    " AND run_id = ANY($3::uuid[]) AND key = ANY($4::text[]) ORDER BY created_at, id LIMIT 2000"
)
_CATALOG = (
    "SELECT key, kind, count(*) AS n, count(DISTINCT run_id) AS runs, max(created_at) AS last,"
    " (array_agg(at ORDER BY created_at DESC))[1] AS last_at,"
    " (array_agg(CASE WHEN kind='array' THEN payload->'axes' ELSE payload->'columns' END"
    "   ORDER BY created_at DESC))[1] AS shape"
    " FROM public.research_results WHERE owner_id=$1 AND scope_id=$2"
    " GROUP BY key, kind ORDER BY key LIMIT 2000"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _result(r: asyncpg.Record) -> Result:
    return Result(
        r["id"],
        r["scope_id"],
        r["run_id"],
        r["key"],
        r["kind"],
        _json(r["payload"]) or {},
        _json(r["at"]) or {},
        r["created_at"],
    )


class PostgresResultStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def add(self, ctx: TenantContext, results: list[Result], now: datetime) -> list[Result]:
        for result in results:
            check_result(result)
        saved: list[Result] = []
        try:
            async with self._db.tenant_transaction(ctx) as conn:
                for r in results:
                    row = await conn.fetchrow(
                        _ADD,
                        ctx.user_id,
                        r.id,
                        r.scope_id,
                        r.run_id,
                        r.key,
                        r.kind,
                        json.dumps(dict(r.at)),
                        r.step,
                        json.dumps(dict(r.payload)),
                        now,
                    )
                    if row is None:
                        raise ResultNotFound
                    saved.append(_result(row))
        except asyncpg.ForeignKeyViolationError:
            raise ResultNotFound from None
        return saved

    @tenant_query
    async def for_runs(
        self, ctx: TenantContext, scope_id: str, run_ids: list[UUID], keys: list[str]
    ) -> list[Result]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_FOR, ctx.user_id, scope_id, run_ids, keys)
        return [_result(r) for r in rows]

    @tenant_query
    async def catalog(self, ctx: TenantContext, scope_id: str) -> list[JsonObject]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_CATALOG, ctx.user_id, scope_id)
        return [
            {
                "key": r["key"],
                "kind": r["kind"],
                "count": r["n"],
                "runs": r["runs"],
                "last_at": _json(r["last_at"]) or {},
                "updated_at": r["last"].isoformat(),
                **describe(r["kind"], _json(r["shape"])),
            }
            for r in rows
        ]
