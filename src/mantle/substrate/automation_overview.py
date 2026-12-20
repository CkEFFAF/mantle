"""One tenant snapshot of automation display metadata (m35 W-03)."""

from mantle.core.tenancy import TenantContext

from .automation_overview_protocol import AutomationItem, AutomationSnapshot
from .database import Database
from .registry import tenant_query
from .workspaces_protocol import NotFound

# Project-based routines are a subset of schedule triggers. Daily hub IDs
# can change after a membership edit, so use the stored target's scope.
# Left joins preserve empty workspaces and unassigned bots in the global view.
_OVERVIEW = """
    WITH target AS (
        SELECT id,key,scope_id FROM public.workspaces
        WHERE owner_id=$1 AND (key=$2 OR id::text=$2)
        UNION ALL
        SELECT NULL::uuid,NULL::text,NULL::text WHERE $2::text IS NULL
    ), members AS (
        SELECT b.id AS bot_id,m.idx
        FROM target w JOIN public.bots b ON b.owner_id=$1
        LEFT JOIN public.workspace_bots m
          ON m.owner_id=b.owner_id AND m.workspace_id=w.id AND m.bot_id=b.id
        WHERE w.id IS NULL OR m.bot_id IS NOT NULL
    ), triggers AS (
        SELECT t.id,t.bot_id,t.kind,t.name,t.enabled,t.next_fire_at,t.last_fired_at,
               t.last_result,t.failure_streak,terminal.status,
               t.kind='schedule' AND EXISTS (
                 SELECT 1 FROM public.workspaces d
                 JOIN public.workspace_bots dm ON dm.owner_id=d.owner_id AND dm.workspace_id=d.id
                 JOIN public.conversations c ON c.owner_id=d.owner_id AND c.kind='project'
                    AND c.scope_id=d.scope_id||'/project:hub'
                 WHERE d.owner_id=$1 AND d.key='daily' AND dm.bot_id=t.bot_id
                    AND t.bot_id=ANY(c.bot_ids) AND c.id::text=t.task_template->>'conversation_id'
               ) AS routine
        FROM members m JOIN public.triggers t ON t.owner_id=$1 AND t.bot_id=m.bot_id
        LEFT JOIN LATERAL (
            SELECT task.status FROM public.trigger_fires f
            JOIN public.tasks task ON task.owner_id=f.owner_id AND task.id=f.task_id
                AND task.trigger_id=t.id AND task.bot_id=t.bot_id
            WHERE t.last_result='queued' AND f.owner_id=t.owner_id AND f.trigger_id=t.id
              AND f.generation=t.version AND f.fired_at=t.last_fired_at AND f.outcome='queued'
              AND task.status IN ('done','failed','cancelled')
            ORDER BY f.dedupe_key LIMIT 1
        ) terminal ON true
        WHERE t.deleted_at IS NULL AND t.kind<>'manual'
    ), reminders AS (
        SELECT r.id,r.bot_id,r.due_at,r.status,task.created_at,task.status AS task_result
        FROM members m JOIN public.bot_reminders r ON r.owner_id=$1 AND r.bot_id=m.bot_id
        CROSS JOIN target w
        LEFT JOIN public.tasks task ON task.owner_id=r.owner_id AND task.id=r.task_id
          AND task.kind='duty' AND task.duty='bot.remind' AND task.bot_id=r.bot_id
          AND task.subject->>'project'=r.scope_id AND task.subject->>'reminder_id'=r.id::text
        WHERE r.status IN ('scheduled','dispatched','failed','budget_exceeded')
          AND (w.id IS NULL OR starts_with(r.scope_id,w.scope_id||'/project:'))
    ), rules AS (
        SELECT r.id,r.name,r.enabled
        FROM public.research_auto_rules r CROSS JOIN target w
        WHERE r.owner_id=$1 AND (w.id IS NULL OR starts_with(r.scope_id,w.scope_id||'/project:'))
    ), history AS (
        SELECT 'research_rule' AS source,f.rule_id AS series,f.id,f.created_at AS at,f.outcome
        FROM rules r JOIN public.research_auto_firings f ON f.owner_id=$1 AND f.rule_id=r.id
        WHERE f.outcome<>'dry_run'
        UNION ALL
        SELECT 'reminder',bot_id,id,coalesce(created_at,due_at),coalesce(task_result,status)
        FROM reminders WHERE status<>'scheduled'
    ), ranked AS (
        SELECT source,series,id,at,outcome,
            row_number() OVER recent AS rn,
            count(*) FILTER (WHERE outcome='done') OVER recent AS successes
        FROM history
        WINDOW recent AS (PARTITION BY source,series ORDER BY at DESC,id DESC)
    ), latest AS (
        SELECT source,series,
            (array_agg(id) FILTER (WHERE rn=1))[1] AS id,
            max(at) AS at,max(outcome) FILTER (WHERE rn=1) AS outcome,
            count(*) FILTER (WHERE outcome='failed' AND successes=0) AS failures
        FROM ranked GROUP BY source,series
    ), items AS (
        SELECT t.id,t.bot_id,CASE WHEN t.routine THEN 'routine' ELSE 'trigger' END AS source,
               t.kind,t.name,t.enabled,CASE WHEN t.enabled THEN t.next_fire_at END AS next_fire_at,
               t.last_fired_at,
               CASE WHEN t.status IS NOT NULL THEN t.status
                    WHEN t.last_result IN ('queued','failed','done','cancelled','skipped')
                    THEN t.last_result END AS last_result,
               CASE t.status WHEN 'failed' THEN t.failure_streak+1 WHEN 'done' THEN 0
                    ELSE t.failure_streak END AS failure_streak
        FROM triggers t CROSS JOIN target w
        WHERE NOT t.routine OR w.id IS NULL OR w.key='daily'
        UNION ALL
        SELECT id,bot_id,'reminder','remind','Bot 自提醒',true,due_at,NULL,NULL,0
        FROM reminders WHERE status='scheduled'
        UNION ALL
        SELECT id,series,'reminder','remind','Bot 自提醒',false,NULL,at,outcome,failures
        FROM latest WHERE source='reminder'
        UNION ALL
        SELECT r.id,NULL,'research_rule','event',r.name,r.enabled,NULL,h.at,h.outcome,
               coalesce(h.failures,0)
        FROM rules r LEFT JOIN latest h ON h.source='research_rule' AND h.series=r.id
    ), catalogue AS (
        SELECT NULL::uuid AS id,bot_id,NULL::text AS source,NULL::text AS kind,
            NULL::text AS name,NULL::boolean AS enabled,NULL::timestamptz AS next_fire_at,
            NULL::timestamptz AS last_fired_at,NULL::text AS last_result,
            NULL::bigint AS failure_streak,idx
        FROM members
        UNION ALL
        SELECT i.*,NULL FROM items i
    )
    SELECT w.id AS workspace,w.key,c.* FROM target w LEFT JOIN catalogue c ON true
    ORDER BY c.idx,c.source COLLATE "C",c.id,c.bot_id
"""


class PostgresAutomationOverviewStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def overview(self, ctx: TenantContext, workspace: str | None) -> AutomationSnapshot:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_OVERVIEW, ctx.user_id, workspace)
        if not rows:
            raise NotFound
        return AutomationSnapshot(
            rows[0]["workspace"],
            rows[0]["key"],
            tuple(r["bot_id"] for r in rows if r["id"] is None and r["bot_id"] is not None),
            tuple(
                AutomationItem(
                    r["id"],
                    r["bot_id"],
                    r["source"],
                    r["kind"],
                    r["name"],
                    r["enabled"],
                    r["next_fire_at"],
                    r["last_fired_at"],
                    r["last_result"],
                    r["failure_streak"],
                )
                for r in rows
                if r["id"] is not None
            ),
        )
