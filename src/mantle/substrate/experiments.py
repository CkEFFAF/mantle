"""PostgreSQL experiments and metric series."""

from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .experiments_protocol import (
    DOCUMENT_TOO_LARGE,
    MAX_DOCUMENT_BYTES,
    MAX_KEYS,
    Experiment,
    ExperimentChanges,
    ExperimentDraft,
    ExperimentNotFound,
    ExperimentPage,
    ExperimentStatus,
    InvalidMetrics,
    MetricKey,
    MetricPoint,
    ProjectSummary,
    check_points,
)
from .registry import tenant_query

_COLUMNS = """id, project, name, status, config, summary, tags, notes, host, device_id,
      created_at, updated_at, last_seen_at, finished_at"""
_CREATE = f"""
    INSERT INTO public.experiments
      (id, owner_kind, owner_id, project, name, config, tags, notes, host, device_id,
       created_at, updated_at, last_seen_at)
    SELECT $1, 'user', $2, $3, $4, $5::jsonb, $6, $7, $8, $9, $10, $10, $10
    WHERE octet_length($5::jsonb::text) <= $11
    RETURNING {_COLUMNS}
"""
_GET = f"SELECT {_COLUMNS} FROM public.experiments WHERE id = $1"
_LIST = f"""
    SELECT {_COLUMNS} FROM public.experiments
    WHERE ($1::text IS NULL OR project = $1)
      AND ($2::text IS NULL OR status = $2)
      AND ($3::timestamptz IS NULL OR (created_at, id) < ($3, $4::uuid))
    ORDER BY created_at DESC, id DESC
    LIMIT $5
"""
_PROJECTS = """
    SELECT project, pg_catalog.count(*) AS experiments,
           pg_catalog.count(*) FILTER (WHERE status = 'running') AS running,
           pg_catalog.max(last_seen_at) AS last_at
    FROM public.experiments
    GROUP BY project
    ORDER BY last_at DESC, project
    LIMIT 500
"""
_UPDATE = f"""
    UPDATE public.experiments SET
      name = COALESCE($2, name),
      status = COALESCE($3, status),
      summary = summary || $4::jsonb,
      config = config || $5::jsonb,
      tags = COALESCE($6::text[], tags),
      notes = COALESCE($7, notes),
      finished_at = CASE
        WHEN COALESCE($3, status) = 'running' THEN NULL
        WHEN status = 'running' THEN $8
        ELSE finished_at
      END,
      updated_at = $8,
      last_seen_at = $8
    WHERE id = $1
      AND octet_length((summary || $4::jsonb)::text) <= $9
      AND octet_length((config || $5::jsonb)::text) <= $9
    RETURNING {_COLUMNS}
"""
_LOCK = "SELECT id FROM public.experiments WHERE id = $1 FOR UPDATE"
_EXISTS = "SELECT id FROM public.experiments WHERE id = $1"
_NEW_KEYS = """
    SELECT pg_catalog.count(*) FROM (
      SELECT DISTINCT key FROM public.experiment_metrics WHERE experiment_id = $1
      UNION
      SELECT pg_catalog.unnest($2::text[])
    ) AS keys
"""
_WRITE = """
    INSERT INTO public.experiment_metrics
      (owner_kind, owner_id, experiment_id, key, step, value, at)
    SELECT 'user', $1, $2, point.key, point.step, point.value, point.at
    FROM ROWS FROM (
      pg_catalog.unnest($3::text[]),
      pg_catalog.unnest($4::bigint[]),
      pg_catalog.unnest($5::float8[]),
      pg_catalog.unnest($6::timestamptz[])
    ) AS point (key, step, value, at)
    ON CONFLICT (experiment_id, key, step) DO UPDATE
      SET value = EXCLUDED.value, at = EXCLUDED.at
"""
_SEEN = """
    UPDATE public.experiments
    SET summary = summary || $2::jsonb, updated_at = $3, last_seen_at = $3
    WHERE id = $1
      AND octet_length((summary || $2::jsonb)::text) <= $4
    RETURNING id
"""
_LATEST = """
    SELECT DISTINCT ON (key) key, value
    FROM public.experiment_metrics
    WHERE experiment_id = $1 AND key = ANY($2::text[])
    ORDER BY key, step DESC
"""
_KEYS = """
    SELECT experiment_id, key, pg_catalog.count(*) AS points, last_step,
           pg_catalog.max(value) FILTER (WHERE step = last_step) AS last_value,
           min_value, pg_catalog.min(step) FILTER (WHERE value = min_value) AS min_step,
           max_value, pg_catalog.min(step) FILTER (WHERE value = max_value) AS max_step
    FROM (
      SELECT experiment_id, key, step, value,
             pg_catalog.max(step) OVER by_key AS last_step,
             pg_catalog.min(value) OVER by_key AS min_value,
             pg_catalog.max(value) OVER by_key AS max_value
      FROM public.experiment_metrics
      WHERE experiment_id = ANY($1::uuid[]) AND ($2::text IS NULL OR key = $2)
      WINDOW by_key AS (PARTITION BY experiment_id, key)
    ) AS points_by_key
    GROUP BY experiment_id, key, last_step, min_value, max_value
    ORDER BY key
"""
_SERIES = """
    SELECT key, step, value, at FROM (
      SELECT key, step, value, at,
             pg_catalog.row_number() OVER (PARTITION BY key ORDER BY step) AS rn,
             pg_catalog.count(*) OVER (PARTITION BY key) AS n
      FROM public.experiment_metrics
      WHERE experiment_id = $1 AND key = ANY($2::text[])
    ) AS ranked
    WHERE n <= $3 OR (rn - 1) % pg_catalog.ceil(n::numeric / $3)::bigint = 0 OR rn = n
    ORDER BY key, step
"""
_CURVES = """
    SELECT experiment_id, key, step, value, at FROM (
      SELECT experiment_id, key, step, value, at,
             pg_catalog.dense_rank() OVER (PARTITION BY experiment_id ORDER BY key) AS place,
             pg_catalog.row_number() OVER (PARTITION BY experiment_id, key ORDER BY step) AS rn,
             pg_catalog.count(*) OVER (PARTITION BY experiment_id, key) AS n
      FROM public.experiment_metrics
      WHERE owner_id = $1 AND experiment_id = ANY($2::uuid[])
    ) AS ranked
    WHERE place <= $3
      AND (n <= $4 OR (rn - 1) % pg_catalog.ceil(n::numeric / $4)::bigint = 0 OR rn = n)
    ORDER BY experiment_id, key, step
"""
_DELETE = "DELETE FROM public.experiments WHERE id = $1 RETURNING id"
_STALE = """
    UPDATE public.experiments
    SET status = 'crashed', finished_at = $2, updated_at = $2
    WHERE status = 'running' AND last_seen_at < $1
        AND NOT EXISTS (SELECT 1 FROM public.background_commands b
            WHERE b.owner_id = experiments.owner_id AND b.run_id = experiments.id
                AND b.status = 'running')
"""


def _stats(row: asyncpg.Record) -> MetricKey:
    return MetricKey(
        row["key"],
        row["points"],
        row["last_step"],
        row["last_value"],
        row["min_value"],
        row["min_step"],
        row["max_value"],
        row["max_step"],
    )


def _experiment(row: asyncpg.Record) -> Experiment:
    return Experiment(
        id=row["id"],
        project=row["project"],
        name=row["name"],
        status=cast(ExperimentStatus, row["status"]),
        config=cast(JsonObject, row["config"]),
        summary=cast(JsonObject, row["summary"]),
        tags=tuple(row["tags"]),
        notes=row["notes"],
        host=row["host"],
        device_id=row["device_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_seen_at=row["last_seen_at"],
        finished_at=row["finished_at"],
    )


class PostgresExperimentStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def create(self, ctx: TenantContext, draft: ExperimentDraft, now: datetime) -> Experiment:
        async with self._database.tenant_transaction(ctx) as conn:
            try:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        _CREATE,
                        draft.id,
                        ctx.user_id,
                        draft.project,
                        draft.name,
                        draft.config,
                        list(draft.tags),
                        draft.notes,
                        draft.host,
                        draft.device_id,
                        now,
                        MAX_DOCUMENT_BYTES,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise ExperimentNotFound from None
        if row is None:
            raise InvalidMetrics(DOCUMENT_TOO_LARGE)
        return _experiment(row)

    @tenant_query
    async def get(self, ctx: TenantContext, experiment_id: UUID) -> Experiment | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, experiment_id)
        return None if row is None else _experiment(row)

    @tenant_query
    async def page(
        self,
        ctx: TenantContext,
        *,
        project: str | None = None,
        status: ExperimentStatus | None = None,
        limit: int = 50,
        cursor: tuple[datetime, UUID] | None = None,
    ) -> ExperimentPage:
        limit = max(1, min(limit, 200))
        after, after_id = cursor if cursor is not None else (None, None)
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, project, status, after, after_id, limit + 1)
        items = [_experiment(row) for row in rows[:limit]]
        more = len(rows) > limit
        return ExperimentPage(items, (items[-1].created_at, items[-1].id) if more else None)

    @tenant_query
    async def projects(self, ctx: TenantContext) -> list[ProjectSummary]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_PROJECTS)
        return [
            ProjectSummary(row["project"], row["experiments"], row["running"], row["last_at"])
            for row in rows
        ]

    @tenant_query
    async def update(
        self, ctx: TenantContext, experiment_id: UUID, changes: ExperimentChanges, now: datetime
    ) -> Experiment:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _UPDATE,
                experiment_id,
                changes.name,
                changes.status,
                changes.summary or {},
                changes.config or {},
                None if changes.tags is None else list(changes.tags),
                changes.notes,
                now,
                MAX_DOCUMENT_BYTES,
            )
            if row is None:
                if await conn.fetchval(_EXISTS, experiment_id) is None:
                    raise ExperimentNotFound
                raise InvalidMetrics(DOCUMENT_TOO_LARGE)
        return _experiment(row)

    @tenant_query
    async def log(
        self, ctx: TenantContext, experiment_id: UUID, points: list[MetricPoint], now: datetime
    ) -> int:
        check_points(points)
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_LOCK, experiment_id) is None:
                raise ExperimentNotFound
            if not points:
                await conn.fetchval(_SEEN, experiment_id, {}, now, MAX_DOCUMENT_BYTES)
                return 0
            keys = sorted({p.key for p in points})
            if await conn.fetchval(_NEW_KEYS, experiment_id, keys) > MAX_KEYS:
                raise InvalidMetrics(f"At most {MAX_KEYS} metric keys per experiment")
            # A batch may repeat a (key, step); the last one wins, as in the fake.
            unique = list({(p.key, p.step): p for p in points}.values())
            await conn.execute(
                _WRITE,
                ctx.user_id,
                experiment_id,
                [p.key for p in unique],
                [p.step for p in unique],
                [p.value for p in unique],
                [p.at for p in unique],
            )
            latest = await conn.fetch(_LATEST, experiment_id, keys)
            values = {r["key"]: r["value"] for r in latest}
            if await conn.fetchval(_SEEN, experiment_id, values, now, MAX_DOCUMENT_BYTES) is None:
                # Roll back the new points too. A retry must never see a partial batch.
                raise InvalidMetrics(DOCUMENT_TOO_LARGE)
        return len(points)

    @tenant_query
    async def keys(self, ctx: TenantContext, experiment_id: UUID) -> list[MetricKey]:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_EXISTS, experiment_id) is None:
                raise ExperimentNotFound
            rows = await conn.fetch(_KEYS, [experiment_id], None)
        return [_stats(row) for row in rows]

    @tenant_query
    async def metric_stats(
        self, ctx: TenantContext, ids: list[UUID], metric: str
    ) -> dict[UUID, MetricKey]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_KEYS, ids, metric)
        return {row["experiment_id"]: _stats(row) for row in rows}

    @tenant_query
    async def series(
        self, ctx: TenantContext, experiment_id: UUID, keys: list[str], max_points: int
    ) -> dict[str, list[MetricPoint]]:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_EXISTS, experiment_id) is None:
                raise ExperimentNotFound
            rows = await conn.fetch(_SERIES, experiment_id, keys, max(2, max_points))
        found: dict[str, list[MetricPoint]] = {}
        for row in rows:
            found.setdefault(row["key"], []).append(
                MetricPoint(row["key"], row["step"], row["value"], row["at"])
            )
        return found

    @tenant_query
    async def curves(
        self, ctx: TenantContext, ids: list[UUID], max_keys: int, max_points: int
    ) -> dict[UUID, dict[str, list[MetricPoint]]]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_CURVES, ctx.user_id, ids, max_keys, max(2, max_points))
        found: dict[UUID, dict[str, list[MetricPoint]]] = {}
        for row in rows:
            found.setdefault(row["experiment_id"], {}).setdefault(row["key"], []).append(
                MetricPoint(row["key"], row["step"], row["value"], row["at"])
            )
        return found

    @tenant_query
    async def delete(self, ctx: TenantContext, experiment_id: UUID) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_DELETE, experiment_id) is None:
                raise ExperimentNotFound

    @tenant_query
    async def mark_stale(self, ctx: TenantContext, before: datetime, now: datetime) -> int:
        async with self._database.tenant_transaction(ctx) as conn:
            status = await conn.execute(_STALE, before, now)
        return int(status.split()[-1])
