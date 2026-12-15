"""Queue a notice once per matching verified destination in the inbox transaction."""

from dataclasses import replace
from uuid import UUID

from .channels_protocol import Channel, send_job
from .database import Connection, Database, DatabaseUnitOfWork
from .inbox_protocol import PRIORITIES, Notice
from .jobs import PostgresJobQueue

_FIELDS = (
    """id,kind,name,minimum,enabled,verified_at,version,requested_at,last_result,last_attempt"""
)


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


async def queue_channels(
    db: Database, unit: DatabaseUnitOfWork, user: UUID, item: Notice, *, promoted: bool = False
) -> Notice:
    if not db.channels_enabled or item.priority == "low":
        return item
    assert unit.tenant is not None
    conn = unit.connection_for(db, unit.tenant)
    allowed = None
    if item.source.bot_id:
        rules = await conn.fetchval(
            "SELECT notify FROM public.bots WHERE owner_id=$1 AND id=$2", user, item.source.bot_id
        )
        if rules is None:
            return item
        rule = rules.get(item.kind)
        if isinstance(rule, dict):
            allowed = rule.get(item.priority)
    rows = await conn.fetch(
        "SELECT id,kind,name,minimum,enabled,verified_at,version,requested_at,last_result,last_attempt FROM public.notification_channels WHERE owner_id=$1 AND enabled",
        user,
    )
    if not rows:
        return item
    # A selected, explicit bot route opts into individual alerts while away.
    if item.kind != "digest.ready" and item.priority != "urgent" and not isinstance(allowed, list):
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
        if PRIORITIES.index(item.priority) < PRIORITIES.index(channel.minimum):
            continue
        if isinstance(allowed, list) and channel.kind not in allowed:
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
