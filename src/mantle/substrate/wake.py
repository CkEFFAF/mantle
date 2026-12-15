"""Read-only, owner-scoped projections for the task repository's wake snapshot."""

from datetime import datetime

from mantle.core.tenancy import TenantContext

from .database import Connection
from .tasks_protocol import Run, Task, wake_since
from .wake_protocol import PreviousRun, WakeFacts

_PREVIOUS = """
    SELECT r.id, r.ended_at, r.status,
           CASE WHEN NOT EXISTS (
             SELECT 1 FROM jsonb_array_elements_text(r.tainted_by) tag
             WHERE tag LIKE 'web:%' OR tag LIKE 'email:%'
           ) THEN r.summary END AS summary,
           jsonb_build_object('next_step', r.checkpoint->'next_step',
                              'turn',r.checkpoint->'turn') AS checkpoint
    FROM public.tasks t JOIN public.runs r ON r.owner_id=t.owner_id AND r.task_id=t.id
    WHERE t.owner_id=$1 AND t.bot_id=$2 AND t.scope_id IS NOT DISTINCT FROM $3
      AND r.ended_at <= $4 AND r.status <> 'cancelled'
      AND (t.id=$5 OR t.created_by->>'bot_version'=$9)
      AND (t.id=$5 OR (t.trigger_id=$6 AND EXISTS (
            SELECT 1 FROM public.trigger_fires a JOIN public.trigger_fires b
              ON b.owner_id=a.owner_id AND b.trigger_id=a.trigger_id AND b.generation=a.generation
            WHERE a.owner_id=t.owner_id AND a.task_id=$5 AND b.task_id=t.id))
        OR (t.workflow_run_id=$7 AND t.created_by->>'node_id'=$8))
    ORDER BY (t.id=$5) DESC, r.ended_at DESC, r.attempt DESC, r.id DESC LIMIT 1
"""

# Only event type, validated record kind and counts leave the database. Run
# events have no scope_id, so resolve those through the owning task.
_CHANGES = """
    SELECT CASE WHEN e.type IN ('record.created','record.updated') THEN
               e.type || ':' || CASE WHEN e.payload->>'type' ~ '^[a-z][a-z0-9_.-]{0,47}$'
                                 THEN e.payload->>'type' ELSE 'other' END
             WHEN e.type='message.created' THEN 'user.message'
             ELSE 'run.failed' END AS label,
           e.trust='untrusted' AS untrusted, count(*) AS n
    FROM public.events e
    WHERE e.owner_kind='user' AND e.owner_id=$1 AND e.ts>$2 AND e.ts<=$3 AND (
      (e.scope_id=$4 AND e.type IN ('record.created','record.updated'))
      OR (e.type='message.created' AND e.actor->>'kind'='user'
             AND e.payload->>'status'='complete'
             AND CASE WHEN $6::uuid IS NULL THEN e.scope_id=$4
                      ELSE e.payload->>'conversation_id'=$6::uuid::text END)
      OR (e.type='run.ended' AND e.payload->>'status'='failed' AND EXISTS (
           SELECT 1 FROM public.tasks t WHERE t.owner_id=$1 AND t.bot_id=$5
           AND CASE WHEN $6::uuid IS NULL THEN t.scope_id=$4 ELSE t.conversation_id=$6 END
           AND t.id::text=e.payload->>'task_id')))
    GROUP BY 1,2 ORDER BY 1,2
"""

_QUESTIONS = """
    SELECT m.id FROM public.messages m JOIN public.conversations c
      ON c.owner_id=m.owner_id AND c.id=m.conversation_id
    WHERE m.owner_id=$1 AND c.archived_at IS NULL
      AND CASE WHEN $4::uuid IS NULL THEN c.scope_id=$2 ELSE c.id=$4 END
      AND m.author_kind='bot' AND m.author_id=$3 AND m.status='complete'
      AND m.provenance->>'routing'='ask' AND m.content->0->>'type'='choice'
      AND m.content->0->>'answered' IS NULL
    ORDER BY m.created_at DESC,m.id LIMIT 8
"""


async def snapshot(
    conn: Connection, ctx: TenantContext, task: Task, run: Run, now: datetime
) -> WakeFacts:
    owner = ctx.user_id
    prior = await conn.fetchrow(
        _PREVIOUS,
        owner,
        task.bot_id,
        task.scope_id,
        run.started_at,
        task.id,
        task.trigger_id,
        task.workflow_run_id,
        task.created_by.get("node_id"),
        str(task.created_by["bot_version"]) if "bot_version" in task.created_by else None,
    )
    previous = PreviousRun(**dict(prior)) if prior else None
    since = wake_since(run, previous.ended_at if previous else task.created_at)
    changes = await conn.fetch(
        _CHANGES, owner, since, now, task.scope_id, task.bot_id, task.conversation_id
    )
    questions = await conn.fetch(
        _QUESTIONS, owner, task.scope_id, task.bot_id, task.conversation_id
    )
    waiting = await conn.fetch(
        """
        SELECT id FROM public.tasks WHERE owner_id=$1 AND bot_id=$2
          AND CASE WHEN $4::uuid IS NULL THEN scope_id=$3 ELSE conversation_id=$4 END
          AND status='waiting' AND waiting_on='user' ORDER BY updated_at DESC,id LIMIT 8
        """,
        owner,
        task.bot_id,
        task.scope_id,
        task.conversation_id,
    )
    approvals = await conn.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status='pending') AS pending,
          (array_agg(status ORDER BY created_at DESC,id) FILTER (WHERE run_id=$4))[1] AS latest
        FROM public.approvals a WHERE a.owner_id=$1 AND a.bot_id=$2
          AND (a.task_id=$3 OR (a.status='pending' AND EXISTS(
              SELECT 1 FROM public.tasks t WHERE t.owner_id=a.owner_id AND t.id=a.task_id
                AND t.bot_id=a.bot_id AND CASE WHEN $6::uuid IS NULL THEN t.scope_id=$5 ELSE t.conversation_id=$6 END)))
        """,
        owner,
        task.bot_id,
        task.id,
        run.id,
        task.scope_id,
        task.conversation_id,
    )
    assert approvals is not None
    trigger = None
    if task.trigger_id is not None:
        trigger = await conn.fetchval(
            """
            SELECT concat_ws(' ',t.kind,t.name,t.spec->>'cron',t.spec->>'timezone',
                             t.spec->>'event_type',t.spec->>'window_seconds')
            FROM public.triggers t JOIN public.trigger_fires f ON f.owner_id=t.owner_id
              AND f.trigger_id=t.id AND f.generation=t.version
            WHERE t.owner_id=$1 AND t.id=$2 AND f.task_id=$3 AND t.deleted_at IS NULL
            """,
            owner,
            task.trigger_id,
            task.id,
        )
    remaining = None
    if task.workflow_run_id is not None:
        remaining = await conn.fetchval(
            """
            SELECT CASE WHEN budget_blocked THEN 0 WHEN max_tokens IS NOT NULL
                        THEN greatest(max_tokens-spent_tokens,0) END
            FROM public.workflow_runs WHERE owner_id=$1 AND id=$2
            """,
            owner,
            task.workflow_run_id,
        )
    return WakeFacts(
        previous,
        trigger,
        remaining,
        tuple((row["label"], row["untrusted"], row["n"]) for row in changes),
        approvals["pending"],
        approvals["latest"],
        tuple(row["id"] for row in questions),
        tuple(row["id"] for row in waiting),
    )
