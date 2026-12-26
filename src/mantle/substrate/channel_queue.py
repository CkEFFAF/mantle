"""Queue a notice once per matching verified destination in the inbox transaction."""

from dataclasses import replace
from uuid import UUID

from .channels_protocol import Channel, ExternalRoute, send_job
from .database import Connection, Database, DatabaseUnitOfWork
from .inbox_protocol import Notice, NoticeSource, WorkspaceNotifications
from .jobs import PostgresJobQueue
from .workspaces import PostgresWorkspaceStore


async def count_activity(
    conn: Connection,
    user: UUID,
    *,
    completed: int = 0,
    failed: int = 0,
    requests: int = 0,
    tokens: int = 0,
) -> None:
    # The owner row is also the digest cut. A transaction delayed past the cut
    # increments the next window even if its original business timestamp is older.
    await conn.execute(
        """UPDATE public.notification_settings SET
          digest_counts=ARRAY[digest_counts[1]+$2,digest_counts[2]+$3,digest_counts[3]+$4,digest_counts[4]+$5],
          away_counts=ARRAY[away_counts[1]+$2,away_counts[2]+$3,away_counts[3]+$4,away_counts[4]+$5]
          WHERE owner_id=$1 AND last_activity IS NOT NULL""",
        user,
        completed,
        failed,
        requests,
        tokens,
    )


_TASK_SCOPE = """
    SELECT CASE WHEN starts_with(t.scope_id,'user:' || t.owner_id::text || '/domain:')
           THEN t.scope_id ELSE coalesce(c.scope_id,t.scope_id) END AS scope_id
    FROM public.tasks t LEFT JOIN public.conversations c
      ON c.owner_id=t.owner_id AND c.id=t.conversation_id
    WHERE t.owner_id=$1 AND t.id=$2 AND t.bot_id=$3
"""
_TRIGGER_SCOPE = """
    SELECT t.bot_id,c.scope_id FROM public.triggers t LEFT JOIN public.conversations c
      ON c.owner_id=t.owner_id AND c.id::text=t.task_template->>'conversation_id'
    WHERE t.owner_id=$1 AND t.id=$2 AND t.deleted_at IS NULL
"""
_RESEARCH_SCOPE = """
    SELECT w.settings FROM public.research_auto_firings f
    JOIN public.research_auto_rules r
      ON r.owner_id=f.owner_id AND r.id=f.rule_id
    LEFT JOIN public.workspaces w ON w.owner_id=r.owner_id
      AND (r.scope_id=w.scope_id OR starts_with(r.scope_id,w.scope_id || '/'))
    WHERE f.owner_id=$1 AND f.id=$2
"""
_LEARNING_SCOPE = """
    SELECT settings FROM public.workspaces WHERE owner_id=$1 AND key='learning'
"""
_REVIEW_SCOPE = """
    SELECT w.settings FROM public.review_councils r
    LEFT JOIN public.workspaces w ON w.owner_id=r.owner_id
      AND (r.scope_id=w.scope_id OR starts_with(r.scope_id,w.scope_id || '/'))
    WHERE r.owner_id=$1 AND r.id=$2
"""
_MEMORY_SCOPE = """
    SELECT w.settings FROM public.memory_questions q
    JOIN public.memory_items m ON m.owner_id=q.owner_id AND m.id=q.existing_memory_id
    LEFT JOIN public.workspaces w ON w.owner_id=m.owner_id
      AND (m.scope_id=w.scope_id OR starts_with(m.scope_id,w.scope_id || '/'))
    WHERE q.owner_id=$1 AND q.id=$2
"""


async def notification_scope(
    db: Database, unit: DatabaseUnitOfWork, source: NoticeSource
) -> tuple[UUID | None, WorkspaceNotifications]:
    """Resolve from tenant-owned sources, never trust a workspace or address from a job."""
    ctx = unit.tenant
    assert ctx is not None
    conn = unit.connection_for(db, ctx)
    user = ctx.user_id
    blocked = WorkspaceNotifications(channels=frozenset())
    if source.connector_change_id:
        # Configuration changes belong to the owner, never a workspace's external channels.
        return None, blocked
    if source.review_id:
        row = await conn.fetchrow(_REVIEW_SCOPE, user, source.review_id)
        if not row:
            return None, blocked
        return None, WorkspaceNotifications.parse(row["settings"] or {})
    if source.exam_plan_id:
        row = await conn.fetchrow(_LEARNING_SCOPE, user)
        return None, WorkspaceNotifications.parse(row["settings"] or {} if row else {})
    if source.research_firing_id or source.question_id:
        if source.research_firing_id:
            row = await conn.fetchrow(_RESEARCH_SCOPE, user, source.research_firing_id)
        else:
            row = await conn.fetchrow(_MEMORY_SCOPE, user, source.question_id)
        if not row:
            return None, blocked
        return None, WorkspaceNotifications.parse(row["settings"] or {})
    bot = source.bot_id
    scope = None
    if source.trigger_id:
        record = await conn.fetchrow(_TRIGGER_SCOPE, user, source.trigger_id)
        if not record:
            return None, blocked
        bot, scope = record["bot_id"], record["scope_id"]
    elif bot and source.task_id:
        record = await conn.fetchrow(_TASK_SCOPE, user, source.task_id, bot)
        if not record:
            return None, blocked
        scope = record["scope_id"]
    elif bot and source.conversation_id:
        scope = await conn.fetchval(
            "SELECT scope_id FROM public.conversations WHERE owner_id=$1 AND id=$2",
            user,
            source.conversation_id,
        )
        if scope is None:
            return None, blocked
    if not bot:
        return None, WorkspaceNotifications()
    settings = await PostgresWorkspaceStore(db).settings_for_bot(ctx, bot, scope, work=unit)
    return bot, WorkspaceNotifications.parse(settings)


async def external_route(db: Database, unit: DatabaseUnitOfWork, item: Notice) -> ExternalRoute:
    bot, workspace = await notification_scope(db, unit, item.source)
    if not bot:
        return ExternalRoute(workspace)
    ctx = unit.tenant
    assert ctx is not None
    conn = unit.connection_for(db, ctx)
    rules = await conn.fetchval(
        "SELECT notify FROM public.bots WHERE owner_id=$1 AND id=$2", ctx.user_id, bot
    )
    if not isinstance(rules, dict):
        return ExternalRoute(workspace, frozenset())
    rule = rules.get(item.kind)
    allowed = rule.get(item.priority) if isinstance(rule, dict) else None
    kinds = (
        frozenset(k for k in allowed if isinstance(k, str)) if isinstance(allowed, list) else None
    )
    return ExternalRoute(workspace, kinds)


async def queue_channels(
    db: Database, unit: DatabaseUnitOfWork, user: UUID, item: Notice, *, promoted: bool = False
) -> Notice:
    if not db.channels_enabled or item.priority == "low":
        return item
    assert unit.tenant is not None
    conn = unit.connection_for(db, unit.tenant)
    route = await external_route(db, unit, item)
    rows = await conn.fetch(
        "SELECT id,kind,name,minimum,enabled,verified_at,version,requested_at,last_result,last_attempt,kinds FROM public.notification_channels WHERE owner_id=$1 AND enabled AND verified_at IS NOT NULL",
        user,
    )
    if not rows:
        return item
    # A selected, explicit bot route opts into individual alerts while away.
    if item.kind != "digest.ready" and item.priority != "urgent" and route.kinds is None:
        away = await conn.fetchval(
            """SELECT last_activity IS NOT NULL AND
            last_activity+away_hours*interval '1 hour'<=$2 AND coalesce((digest->>'enabled')::boolean,true)
            FROM public.notification_settings WHERE owner_id=$1""",
            user,
            item.updated_at,
        )
        if away:
            return item.model_copy(
                update={"delivered": item.delivered.model_copy(update={"digest": True})}
            )
    results = dict(item.delivered.external)
    for raw in rows:
        channel = Channel.model_validate(dict(raw))
        if not route.allows(channel, item):
            continue
        prior = results.get(str(channel.id))
        if prior and not (promoted and prior == "queued"):
            continue
        draft = send_job(user, channel, item.snoozed_until or item.updated_at, item.id)
        if prior:
            draft = replace(draft, idempotency_key="urgent:" + draft.idempotency_key)
        await PostgresJobQueue(db).enqueue(draft, item.updated_at, work=unit)
        results[str(channel.id)] = "queued"
    return item.model_copy(
        update={"delivered": item.delivered.model_copy(update={"external": results})}
    )
