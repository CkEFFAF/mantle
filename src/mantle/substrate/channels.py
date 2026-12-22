"""Tenant delivery routes, wrapped destination keys, queue fencing and digest checkpoints."""

import hmac
import secrets
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

import asyncpg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from mantle.core.tenancy import TenantContext

from .actions import record_action
from .channel_queue import external_route, queue_channels
from .channels_protocol import (
    MORNING,
    SEND,
    Channel,
    ChannelChange,
    ChannelChanged,
    ChannelLimit,
    ChannelMissing,
    ChannelTarget,
    NewChannel,
    Outgoing,
    Result,
    Schedule,
    Summary,
    digest_job,
    proof,
    send_job,
    trial_job,
)
from .database import Connection, Database
from .events_protocol import EventActor, EventDraft, EventLog
from .inbox import _GET as GET_NOTICE
from .inbox import _INSERT as INSERT_NOTICE
from .inbox import _lock
from .inbox_protocol import (
    PRIORITIES,
    Channels,
    Delivery,
    Notice,
    NoticeSource,
    QuietHours,
    changed,
    quiet_until,
)
from .jobs import PostgresJobQueue
from .jobs_protocol import Job
from .protocol import Owner
from .registry import tenant_query

_READ = """SELECT id,kind,name,minimum,enabled,verified_at,version,requested_at,last_result,last_attempt,kinds,destination,failures,generation FROM public.notification_channels
            WHERE owner_id=$1 AND id=$2 FOR UPDATE"""
_SUMMARY = """
    SELECT count(*) FROM public.notifications WHERE owner_id=$1 AND resolved_at IS NULL
        AND kind IN ('approval.requested','task.waiting','message.question','memory.question')
        AND created_at<=$2
"""


def _channel(row: asyncpg.Record) -> Channel:
    return Channel.model_validate({key: row[key] for key in Channel.model_fields})


def _seal(key: bytes, data: bytes, aad: bytes) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, data, aad)


def _open(key: bytes, data: bytes, aad: bytes) -> bytes:
    return AESGCM(key).decrypt(data[:12], data[12:], aad)


async def _row(conn: Connection, user: UUID, key: UUID) -> asyncpg.Record:
    row = await conn.fetchrow(_READ, user, key)
    if not row:
        raise ChannelMissing
    return row


async def _limit(conn: Connection, user: UUID, now: datetime) -> None:
    window = await conn.fetchrow(
        """SELECT channel_window,channel_attempts FROM public.notification_settings
              WHERE owner_id=$1 FOR UPDATE""",
        user,
    )
    assert window
    reset = not window["channel_window"] or window["channel_window"] <= now - timedelta(hours=1)
    if not reset and window["channel_attempts"] >= 8:
        raise ChannelLimit
    await conn.execute(
        """UPDATE public.notification_settings SET channel_window=$2,channel_attempts=$3
        WHERE owner_id=$1""",
        user,
        now if reset else window["channel_window"],
        1 if reset else window["channel_attempts"] + 1,
    )


class PostgresChannelStore:
    def __init__(self, db: Database, events: EventLog):
        self.db = db
        self.events = events
        self.queue = PostgresJobQueue(db)

    async def _key(self, conn: Connection, user: UUID, *, create: bool = False) -> bytes:
        ring = self.db.action_keys
        if ring is None:
            raise RuntimeError("Channel keys unavailable")
        aad = b"notification-dek-v1" + user.bytes
        row = await conn.fetchrow(
            """SELECT channel_kid,channel_dek FROM public.notification_settings
                                WHERE owner_id=$1""",
            user,
        )
        if row and row["channel_dek"]:
            kid = row["channel_kid"]
            raw = _open(ring.keys_by_id()[kid].get_secret_value(), row["channel_dek"], aad)
            if not create or kid == ring.active_id:
                return raw
        elif create:
            raw = secrets.token_bytes(32)
        else:
            raise RuntimeError("Channel key missing")
        await conn.execute(
            """UPDATE public.notification_settings SET channel_kid=$2,channel_dek=$3
            WHERE owner_id=$1""",
            user,
            ring.active_id,
            _seal(ring.active.get_secret_value(), raw, aad),
        )
        return raw

    @tenant_query
    async def list_channels(self, ctx: TenantContext) -> list[Channel]:
        async with self.db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """SELECT id,kind,name,minimum,enabled,verified_at,version,requested_at,last_result,last_attempt,kinds FROM public.notification_channels
                WHERE owner_id=$1 ORDER BY id""",
                ctx.user_id,
            )
            return [_channel(r) for r in rows]

    @tenant_query
    async def create(
        self, ctx: TenantContext, key: UUID, body: NewChannel, now: datetime
    ) -> Channel:
        user = ctx.user_id
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            await _lock(conn, user)
            await _limit(conn, user, now)
            if (
                await conn.fetchval(
                    "SELECT count(*) FROM public.notification_channels WHERE owner_id=$1", user
                )
                >= 16
            ):
                raise ChannelLimit
            dek = await self._key(conn, user, create=True)
            target = body.destination
            if body.kind == "web_push" and self.db.action_keys:
                target = target.model_copy(
                    update={"vapid_kid": SecretStr(self.db.action_keys.active_id)}
                )
            crypt = _seal(dek, target.encode(), user.bytes + key.bytes + body.kind.encode())
            await conn.execute(
                """INSERT INTO public.notification_channels(
                owner_kind,owner_id,id,kind,name,minimum,destination,requested_at)
                VALUES('user',$1,$2,$3,$4,$5,$6,$7)""",
                user,
                key,
                body.kind,
                body.name,
                body.minimum,
                crypt,
                now,
            )
            result = _channel(await _row(conn, user, key))
            await self.queue.enqueue(send_job(user, result, now), now, work=unit)
            await self.events.append(ctx, changed(ctx, "settings"), uow=unit)
            return result

    @tenant_query
    async def verify(
        self, ctx: TenantContext, key: UUID, code: str, now: datetime
    ) -> Channel | None:
        user = ctx.user_id
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await _row(conn, user, key)
            if (
                row["verified_at"]
                or row["requested_at"] <= now - timedelta(minutes=10)
                or row["failures"] >= 5
            ):
                raise ChannelChanged
            expected = proof(await self._key(conn, user), user, key, row["generation"])
            if not hmac.compare_digest(expected.encode(), code.encode()):
                await conn.execute(
                    "UPDATE public.notification_channels SET failures=failures+1 WHERE owner_id=$1 AND id=$2",
                    user,
                    key,
                )
                return None
            await conn.execute(
                """UPDATE public.notification_channels SET enabled=true,verified_at=$3,version=version+1,
               last_result=NULL,last_attempt=NULL WHERE owner_id=$1 AND id=$2""",
                user,
                key,
                now,
            )
            await self.events.append(ctx, changed(ctx, "settings"), uow=unit)
            return _channel(await _row(conn, user, key))

    @tenant_query
    async def resend(self, ctx: TenantContext, key: UUID, now: datetime) -> Channel:
        user = ctx.user_id
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            await _lock(conn, user)
            row = await _row(conn, user, key)
            if row["verified_at"]:
                raise ChannelChanged
            if row["requested_at"] > now - timedelta(minutes=1):
                raise ChannelLimit
            await _limit(conn, user, now)
            await conn.execute(
                """UPDATE public.notification_channels SET generation=generation+1,
                failures=0,requested_at=$3,version=version+1,last_result=NULL,last_attempt=NULL WHERE owner_id=$1 AND id=$2""",
                user,
                key,
                now,
            )
            result = _channel(await _row(conn, user, key))
            await self.queue.enqueue(send_job(user, result, now), now, work=unit)
            await self.events.append(ctx, changed(ctx, "settings"), uow=unit)
            return result

    @tenant_query
    async def test(self, ctx: TenantContext, key: UUID, attempt: UUID, now: datetime) -> Channel:
        user = ctx.user_id
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            await _lock(conn, user)
            row = await _row(conn, user, key)
            if not row["verified_at"]:
                raise ChannelChanged
            await _limit(conn, user, now)
            # Clear the last result, so the next one read belongs to this message.
            await conn.execute(
                """UPDATE public.notification_channels SET last_result=NULL,last_attempt=NULL
                WHERE owner_id=$1 AND id=$2""",
                user,
                key,
            )
            result = _channel(await _row(conn, user, key))
            await self.queue.enqueue(trial_job(user, result, now, attempt), now, work=unit)
            return result

    @tenant_query
    async def update(self, ctx: TenantContext, key: UUID, body: ChannelChange) -> Channel:
        user = ctx.user_id
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await _row(conn, user, key)
            if not row["verified_at"] or body.version != row["version"]:
                raise ChannelChanged
            await conn.execute(
                """UPDATE public.notification_channels SET enabled=$3,
                minimum=$4,kinds=$5,version=version+1 WHERE owner_id=$1 AND id=$2""",
                user,
                key,
                body.enabled,
                body.minimum,
                list(body.kinds) if body.kinds else None,
            )
            await self.events.append(ctx, changed(ctx, "settings"), uow=unit)
            return _channel(await _row(conn, user, key))

    @tenant_query
    async def remove(self, ctx: TenantContext, key: UUID, version: int) -> None:
        user = ctx.user_id
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await _row(conn, user, key)
            if version != row["version"]:
                raise ChannelChanged
            await conn.execute(
                "DELETE FROM public.notification_channels WHERE owner_id=$1 AND id=$2", user, key
            )
            await self.events.append(ctx, changed(ctx, "settings"), uow=unit)

    @tenant_query
    async def prepare(self, ctx: TenantContext, job: Job, now: datetime) -> Outgoing | None:
        user = ctx.user_id
        if (
            job.owner_id != user
            or job.kind != SEND
            or not job.locked_until
            or job.locked_until <= now
        ):
            return None
        key = UUID(job.payload["channel"])
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await conn.fetchrow(_READ, user, key)
            if not row or row["version"] != int(job.payload["version"]):
                return None
            item = _channel(row)
            notice = None
            if source := job.payload.get("notice"):
                if not item.enabled:
                    return None
                raw = await conn.fetchrow(GET_NOTICE, user, UUID(source))
                if not raw:
                    return None
                notice = Notice.model_validate(dict(raw))
                if notice.delivered.external.get(str(key)) not in ("queued", "retrying"):
                    return None
                policy = await conn.fetchrow(
                    """SELECT quiet_hours,digest,last_activity,away_hours
                    FROM public.notification_settings WHERE owner_id=$1""",
                    user,
                )
                if notice.read_at or not policy:
                    return None
                if notice.kind == "digest.ready" and not policy["digest"].get("enabled", True):
                    return None
                route = await external_route(self.db, unit, notice)
                if not route.allows(item, notice):
                    return None
                hold = notice.snoozed_until
                if notice.priority != "urgent":
                    hours = route.workspace.quiet_hours or QuietHours.model_validate(
                        policy["quiet_hours"]
                    )
                    quiet = quiet_until(now, hours)
                    if quiet and (not hold or quiet > hold):
                        hold = quiet
                if hold and hold > now:
                    later = send_job(user, item, hold, notice.id)
                    await self.queue.enqueue(
                        replace(
                            later,
                            idempotency_key=f"hold:{job.id}:{int(hold.timestamp())}",
                            payload={
                                **later.payload,
                                "delivery": job.payload.get("delivery", str(job.id)),
                            },
                            max_attempts=job.max_attempts - job.attempts + 1,
                        ),
                        now,
                        work=unit,
                    )
                    return None
                if notice.source.approval_id and not await conn.fetchval(
                    """
                    SELECT 1 FROM public.approvals WHERE owner_id=$1 AND id=$2 AND status='pending'
                    AND (expires_at IS NULL OR expires_at>$3)
                """,
                    user,
                    notice.source.approval_id,
                    now,
                ):
                    return None
            elif not job.payload.get("test") and (
                item.verified_at
                or row["failures"] >= 5
                or item.last_result == "sent"
                or item.requested_at <= now - timedelta(minutes=10)
            ):
                return None
            dek = await self._key(conn, user)
            dest = ChannelTarget.model_validate_json(
                _open(dek, row["destination"], user.bytes + key.bytes + item.kind.encode())
            )
            test = bool(job.payload.get("test"))
            code = None if notice or test else proof(dek, user, key, row["generation"])
            await record_action(
                self.db,
                conn,
                ctx,
                "notification.send",
                key,
                f"user:{user}",
                now,
                before=item.version,
                after=item.version,
                inverse=None,
                actor="writer",
                sensitive=True,
            )
            return Outgoing(item, dest, code, notice, test)

    @tenant_query
    async def finish(self, ctx: TenantContext, job: Job, result: Result, now: datetime) -> None:
        if job.owner_id != ctx.user_id or job.kind != SEND:
            raise ChannelMissing
        user = ctx.user_id
        key = UUID(job.payload["channel"])
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await conn.fetchrow(_READ, user, key)
            if not row or row["version"] != int(job.payload["version"]):
                return
            if source := job.payload.get("notice"):
                if not await conn.fetchval(
                    """
                    UPDATE public.notifications
                    SET delivered=jsonb_set(delivered,ARRAY['external',$3::text],to_jsonb($4::text))
                    WHERE owner_id=$1 AND id=$2 AND delivered->'external'->>$3::text IN ('queued','retrying')
                    RETURNING true""",
                    user,
                    UUID(source),
                    str(key),
                    result,
                ):
                    return
            elif not job.payload.get("test") and row["last_result"] == "sent":
                return
            await conn.execute(
                """UPDATE public.notification_channels SET last_result=$3,last_attempt=$4
                WHERE owner_id=$1 AND id=$2""",
                user,
                key,
                result,
                now,
            )
            await self.events.append(ctx, changed(ctx, "updated"), uow=unit)

    @tenant_query
    async def schedule(self, ctx: TenantContext) -> Schedule | None:
        async with self.db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                """SELECT digest_zone AS zone,digest_hour AS hour,away_hours
                FROM public.notification_settings WHERE owner_id=$1 AND last_activity IS NOT NULL""",
                ctx.user_id,
            )
            return Schedule.model_validate(dict(row)) if row else None

    @tenant_query
    async def activity(
        self,
        ctx: TenantContext,
        now: datetime,
        key: UUID,
        *,
        settings: Schedule | None = None,
        job: Job | None = None,
        initialize: bool = False,
    ) -> Summary | None:
        user = ctx.user_id
        if job and (job.kind != MORNING or job.owner_id != user):
            raise ChannelMissing
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            await _lock(conn, user)
            row = await conn.fetchrow(
                """SELECT last_activity,last_digest,next_digest,digest_zone,digest_hour,away_hours,
                    digest_counts,away_counts,channels,digest,quiet_hours FROM public.notification_settings WHERE owner_id=$1""",
                user,
            )
            assert row
            prior: datetime | None = row["last_activity"]
            due: datetime | None = row["next_digest"]
            if job and (
                not due or due > now or job.payload.get("due") != str(int(due.timestamp()))
            ):
                return None
            if initialize and prior:
                settings = None
            plan = settings or Schedule(
                zone=row["digest_zone"], hour=row["digest_hour"], away_hours=row["away_hours"]
            )
            # A visible visit also catches up when a morning job has exhausted retries.
            overdue = bool(due and due <= now)
            next_at = plan.next(now) if overdue or settings or not due else due
            if due != next_at:
                await self.queue.enqueue(digest_job(user, next_at), now, work=unit)
            since: datetime | None = row["last_digest"]
            if not overdue and prior:
                since = max(prior, since or prior)
            ready = bool(overdue or (since and now - since >= timedelta(hours=plan.away_hours)))
            first = prior is None
            await conn.execute(
                """UPDATE public.notification_settings SET last_activity=$2,
                next_digest=$3,last_digest=$4,digest_zone=$5,digest_hour=$6,away_hours=$7,
                digest_counts=CASE WHEN $8 THEN '{0,0,0,0}'::bigint[] ELSE digest_counts END,
                away_counts='{0,0,0,0}'::bigint[] WHERE owner_id=$1""",
                user,
                prior if job else max(prior or now, now),
                next_at,
                now if ready or first else row["last_digest"],
                plan.zone,
                plan.hour,
                plan.away_hours,
                ready or first,
            )
            if settings:
                await self.events.append(ctx, changed(ctx, "settings"), uow=unit)
            if not ready or not since or since >= now or not row["digest"].get("enabled", True):
                return None
            totals = row["digest_counts"] if overdue else row["away_counts"]
            questions = await conn.fetchval(_SUMMARY, user, now)
            # Rely on the existing locked digest checkpoint for at most one
            # learning reminder per morning. Away summaries do not repeat it.
            learning_due = 0
            if overdue:
                learning_due = await conn.fetchval(
                    "SELECT count(*) FROM public.learn_reviews WHERE owner_id=$1 AND due_at<=$2",
                    user,
                    now,
                )
            ordinary = bool(any(totals) or questions)
            if not ordinary and not learning_due:
                return None
            if learning_due:
                await self.events.append(
                    ctx,
                    EventDraft(
                        Owner.user(user),
                        EventActor("system", None, "internal"),
                        "learning.review.due",
                        {"user_id": str(user), "count": learning_due},
                    ),
                    uow=unit,
                )
            summary = Summary(
                since=since,
                until=now,
                completed=totals[0],
                failed=totals[1],
                questions=questions,
                learning_due=learning_due,
                requests=totals[2],
                tokens=totals[3],
            )
            prefs = Channels.model_validate(row["channels"])
            visible = prefs.in_app and PRIORITIES.index(prefs.minimum) <= PRIORITIES.index("normal")
            item = Notice(
                kind="digest.ready",
                priority="normal",
                title=f"每日摘要 · {learning_due} 项复习到期"
                if learning_due
                else "Activity summary",
                body=summary.model_dump_json(),
                source=NoticeSource(digest_id=key),
                id=key,
                link="/inbox",
                dedupe_key=None,
                delivered=Delivery(in_app=visible, digest=True),
                snoozed_until=quiet_until(now, QuietHours.model_validate(row["quiet_hours"])),
                created_at=now,
                updated_at=now,
            )
            # Learning data is for the owner's inbox. External renderers
            # retain the original activity totals only.
            if ordinary:
                item = await queue_channels(self.db, unit, user, item)
            await conn.execute(
                INSERT_NOTICE,
                user,
                key,
                item.kind,
                item.priority,
                item.title,
                item.body,
                item.link,
                None,
                1,
                item.source.model_dump(mode="json", exclude_none=True),
                item.snoozed_until,
                item.delivered.model_dump(),
                now,
                now,
            )
            await self.events.append(ctx, changed(ctx, "received"), uow=unit)
            return summary
