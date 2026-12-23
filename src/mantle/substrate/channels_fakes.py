"""In-memory channel contract with the same version, verification and activity fences."""

import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .channels_protocol import (
    MORNING,
    SEND,
    Channel,
    ChannelChange,
    ChannelChanged,
    ChannelLimit,
    ChannelMissing,
    ChannelTarget,
    ExternalRoute,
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
from .inbox_protocol import Notice, quiet_until
from .jobs_protocol import Job, JobDraft


@dataclass
class _Row:
    card: Channel
    destination: ChannelTarget = field(repr=False)
    generation: int = 1
    failures: int = 0


class InMemoryChannelStore:
    def __init__(self) -> None:
        self._secret = secrets.token_bytes(32)
        self.rows: dict[tuple[UUID, UUID], _Row] = {}
        self.jobs: list[JobDraft] = []
        self.review_dates: dict[tuple[UUID, UUID], datetime] = {}
        self.routes: dict[tuple[UUID, UUID], ExternalRoute] = {}
        self.notices: dict[tuple[UUID, UUID], Notice] = {}
        self.throttle: dict[UUID, tuple[datetime, int]] = {}
        self.activity_at: dict[UUID, tuple[datetime, Schedule, datetime, datetime]] = {}

    def _get(self, user: UUID, key: UUID) -> _Row:
        if not (entry := self.rows.get((user, key))):
            raise ChannelMissing
        return entry

    def _limit(self, user: UUID, now: datetime) -> None:
        start, n = self.throttle.get(user, (now, 0))
        if start <= now - timedelta(hours=1):
            start, n = now, 0
        if n >= 8:
            raise ChannelLimit
        self.throttle[user] = (start, n + 1)

    async def list_channels(self, ctx: TenantContext) -> list[Channel]:
        return [v.card for (u, _), v in sorted(self.rows.items()) if u == ctx.user_id]

    async def create(
        self, ctx: TenantContext, key: UUID, body: NewChannel, now: datetime
    ) -> Channel:
        if len(await self.list_channels(ctx)) >= 16:
            raise ChannelLimit
        self._limit(ctx.user_id, now)
        card = Channel(
            id=key,
            kind=body.kind,
            name=body.name,
            minimum=body.minimum,
            enabled=False,
            verified_at=None,
            version=1,
            requested_at=now,
            last_result=None,
            last_attempt=None,
        )
        self.rows[ctx.user_id, key] = _Row(card, body.destination)
        self.jobs.append(send_job(ctx.user_id, card, now))
        return card

    async def verify(
        self, ctx: TenantContext, key: UUID, code: str, now: datetime
    ) -> Channel | None:
        row = self._get(ctx.user_id, key)
        if (
            row.card.verified_at
            or row.failures >= 5
            or row.card.requested_at <= now - timedelta(minutes=10)
        ):
            raise ChannelChanged
        if not hmac.compare_digest(
            proof(self._secret, ctx.user_id, key, row.generation).encode(), code.encode()
        ):
            row.failures += 1
            return None
        row.card = row.card.model_copy(
            update={
                "enabled": True,
                "verified_at": now,
                "version": row.card.version + 1,
                "last_result": None,
                "last_attempt": None,
            }
        )
        return row.card

    async def resend(self, ctx: TenantContext, key: UUID, now: datetime) -> Channel:
        row = self._get(ctx.user_id, key)
        if row.card.verified_at:
            raise ChannelChanged
        if now - row.card.requested_at < timedelta(minutes=1):
            raise ChannelLimit
        self._limit(ctx.user_id, now)
        row.failures = 0
        row.generation += 1
        row.card = row.card.model_copy(
            update={
                "version": row.card.version + 1,
                "requested_at": now,
                "last_result": None,
                "last_attempt": None,
            }
        )
        self.jobs.append(send_job(ctx.user_id, row.card, now))
        return row.card

    async def test(self, ctx: TenantContext, key: UUID, attempt: UUID, now: datetime) -> Channel:
        row = self._get(ctx.user_id, key)
        if not row.card.verified_at:
            raise ChannelChanged
        self._limit(ctx.user_id, now)
        row.card = row.card.model_copy(update={"last_result": None, "last_attempt": None})
        self.jobs.append(trial_job(ctx.user_id, row.card, now, attempt))
        return row.card

    async def update(self, ctx: TenantContext, key: UUID, body: ChannelChange) -> Channel:
        row = self._get(ctx.user_id, key)
        if not row.card.verified_at or row.card.version != body.version:
            raise ChannelChanged
        row.card = row.card.model_copy(update={**body.model_dump(), "version": body.version + 1})
        return row.card

    async def remove(self, ctx: TenantContext, key: UUID, version: int) -> None:
        if self._get(ctx.user_id, key).card.version != version:
            raise ChannelChanged
        del self.rows[ctx.user_id, key]

    async def prepare(self, ctx: TenantContext, job: Job, now: datetime) -> Outgoing | None:
        if (
            job.owner_id != ctx.user_id
            or job.kind != SEND
            or not job.locked_until
            or job.locked_until <= now
        ):
            return None
        key = UUID(job.payload["channel"])
        entry = self.rows.get((ctx.user_id, key))
        if not entry or entry.card.version != int(job.payload["version"]):
            return None
        if notice_id := job.payload.get("notice"):
            n = self.notices.get((ctx.user_id, UUID(notice_id)))
            if (
                not n
                or not entry.card.enabled
                or n.read_at
                or n.delivered.external.get(str(key)) not in ("queued", "retrying")
            ):
                return None
            route = self.routes.get((ctx.user_id, n.id), ExternalRoute())
            if not route.allows(entry.card, n):
                return None
            hold = n.snoozed_until
            if route.workspace.quiet_hours and n.priority != "urgent":
                quiet = quiet_until(now, route.workspace.quiet_hours)
                if quiet and (not hold or quiet > hold):
                    hold = quiet
            if hold and hold > now:
                self.jobs.append(send_job(ctx.user_id, entry.card, hold, n.id))
                return None
            return Outgoing(entry.card, entry.destination, notice=n)
        if job.payload.get("test"):
            return Outgoing(entry.card, entry.destination, test=True)
        if (
            entry.card.verified_at
            or entry.failures >= 5
            or entry.card.last_result == "sent"
            or now - entry.card.requested_at >= timedelta(minutes=10)
        ):
            return None
        return Outgoing(
            entry.card, entry.destination, proof(self._secret, ctx.user_id, key, entry.generation)
        )

    async def finish(self, ctx: TenantContext, job: Job, result: Result, now: datetime) -> None:
        if job.owner_id != ctx.user_id or job.kind != SEND:
            raise ChannelMissing
        key = UUID(job.payload["channel"])
        entry = self.rows.get((ctx.user_id, key))
        if not entry or entry.card.version != int(job.payload["version"]):
            return
        if notice_id := job.payload.get("notice"):
            n = self.notices.get((ctx.user_id, UUID(notice_id)))
            if not n or n.delivered.external.get(str(key)) not in ("queued", "retrying"):
                return
            n.delivered.external[str(key)] = result
        elif not job.payload.get("test") and entry.card.last_result == "sent":
            return
        entry.card = entry.card.model_copy(update={"last_result": result, "last_attempt": now})

    async def schedule(self, ctx: TenantContext) -> Schedule | None:
        record = self.activity_at.get(ctx.user_id)
        return record[1] if record else None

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
        if job and (job.kind != MORNING or job.owner_id != ctx.user_id):
            raise ChannelMissing
        saved = self.activity_at.get(ctx.user_id)
        if initialize and saved:
            settings = None
        plan = settings or await self.schedule(ctx) or Schedule(zone="UTC", hour=8, away_hours=6)
        if job and (
            not saved or saved[2] > now or str(int(saved[2].timestamp())) != job.payload.get("due")
        ):
            return None
        prior, _, due, checkpoint = saved or (now, plan, plan.next(now), now)
        overdue = due <= now
        next_at = plan.next(now) if overdue or settings else due
        if not saved or next_at != due:
            self.jobs.append(digest_job(ctx.user_id, next_at))
        ready = overdue or now - max(checkpoint, prior) >= timedelta(hours=plan.away_hours)
        self.activity_at[ctx.user_id] = (
            prior if job else max(prior, now),
            plan,
            next_at,
            now if ready else checkpoint,
        )
        since = checkpoint if overdue else max(checkpoint, prior)
        questions = sum(
            1
            for (owner, _), n in self.notices.items()
            if owner == ctx.user_id
            and n.kind
            in ("approval.requested", "task.waiting", "message.question", "memory.question")
            and not n.read_at
        )
        learning_due = (
            sum(owner == ctx.user_id and at <= now for (owner, _), at in self.review_dates.items())
            if overdue
            else 0
        )
        if not ready or not (questions or learning_due) or since >= now:
            return None
        return Summary(
            since=since,
            until=now,
            completed=0,
            failed=0,
            questions=questions,
            learning_due=learning_due,
            requests=0,
            tokens=0,
        )
