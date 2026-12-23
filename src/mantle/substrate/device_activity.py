"""Device work from runs, experiments and transfers. Reads only; each source keeps its own state."""

from collections.abc import Mapping, Sequence
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .device_activity_protocol import DeviceWork, LinkChange
from .registry import tenant_query

# $2 narrows to one device, $3 to running work. An experiment started from the queue is listed once,
# with the queue's device, because its own record may not name one.
_WORK = """
SELECT * FROM (
    SELECT r.id, r.device_id, 'task' AS kind, t.title AS title,
           CASE r.status WHEN 'lost' THEN 'failed' ELSE r.status END AS state,
           r.started_at, r.ended_at, r.error_code
    FROM public.runs r JOIN public.tasks t ON t.owner_id = r.owner_id AND t.id = r.task_id
    WHERE r.owner_id = $1 AND r.device_id IS NOT NULL AND r.started_at IS NOT NULL
      AND ($2::uuid IS NULL OR r.device_id = $2) AND (NOT $3 OR r.status = 'running')
    UNION ALL
    SELECT q.id, q.device_id, 'experiment', v.title,
           CASE q.state WHEN 'dispatching' THEN 'running'
                        WHEN 'failed_to_start' THEN 'failed' ELSE q.state END,
           q.started_at, q.ended_at, NULL
    FROM public.research_queue_items q
    JOIN public.research_variants v ON v.owner_id = q.owner_id AND v.id = q.variant_id
    WHERE q.owner_id = $1 AND q.device_id IS NOT NULL AND q.started_at IS NOT NULL
      AND q.state <> 'queued'
      AND ($2::uuid IS NULL OR q.device_id = $2)
      AND (NOT $3 OR q.state IN ('dispatching', 'running'))
    UNION ALL
    SELECT e.id, e.device_id, 'experiment', e.name,
           CASE e.status WHEN 'finished' THEN 'done' WHEN 'crashed' THEN 'failed' ELSE e.status END,
           e.created_at, e.finished_at, NULL
    FROM public.experiments e
    WHERE e.owner_id = $1 AND e.device_id IS NOT NULL
      AND ($2::uuid IS NULL OR e.device_id = $2) AND (NOT $3 OR e.status = 'running')
      AND NOT EXISTS (SELECT 1 FROM public.research_queue_items q
                      WHERE q.owner_id = e.owner_id AND q.run_id = e.id
                        AND q.device_id = e.device_id)
    UNION ALL
    SELECT x.id, d.id, 'transfer', regexp_replace(x.source->>'path', '^.*[/\\\\]', ''),
           CASE x.status WHEN 'verifying' THEN 'running' ELSE x.status END,
           x.created_at,
           CASE WHEN x.status IN ('done', 'failed', 'cancelled') THEN x.updated_at END,
           x.error_code
    FROM public.transfers x
    CROSS JOIN LATERAL (SELECT DISTINCT end_id AS id
                        FROM unnest(ARRAY[x.source_device, x.dest_device]) AS end_id
                        WHERE end_id IS NOT NULL) d
    WHERE x.owner_id = $1 AND ($2::uuid IS NULL OR d.id = $2)
      AND (NOT $3 OR x.status IN ('running', 'verifying'))
) work
ORDER BY started_at DESC, id DESC LIMIT $4
"""


def _work(row: asyncpg.Record) -> DeviceWork:
    return DeviceWork(
        row["id"],
        row["device_id"],
        row["kind"],
        row["title"],
        row["state"],
        row["started_at"],
        row["ended_at"],
        row["error_code"],
    )


class PostgresDeviceActivity:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def recent(
        self, ctx: TenantContext, device_id: UUID, limit: int = 50
    ) -> Sequence[DeviceWork]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_WORK, ctx.user_id, device_id, False, limit)
        return [_work(row) for row in rows]

    @tenant_query
    async def link_changes(
        self, ctx: TenantContext, device_id: UUID, limit: int = 20
    ) -> Sequence[LinkChange]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """
                SELECT ts, type FROM public.events
                WHERE owner_kind = 'user' AND owner_id = $1
                  AND type IN ('device.online', 'device.offline')
                  AND payload->>'device_id' = $2
                ORDER BY id DESC LIMIT $3
                """,
                ctx.user_id,
                str(device_id),
                limit,
            )
        return [LinkChange(row["ts"], row["type"] == "device.online") for row in rows]

    @tenant_query
    async def running(self, ctx: TenantContext) -> Mapping[UUID, DeviceWork]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_WORK, ctx.user_id, None, True, 500)
        found: dict[UUID, DeviceWork] = {}
        for row in rows:
            found.setdefault(row["device_id"], _work(row))
        return found
