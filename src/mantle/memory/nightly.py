"""Nightly lifecycle decisions. The only model work is queued for the embedding worker."""

from datetime import date, datetime, timedelta

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust
from mantle.substrate.jobs_protocol import Job, JobQueue
from mantle.substrate.memory_protocol import MemoryItem
from mantle.substrate.nightly_protocol import (
    EXPIRE_QUESTIONS,
    NIGHTLY,
    PAGE,
    SCHEDULE,
    Action,
    Night,
    NightSchedule,
    NightStore,
    Signals,
    observation_decay,
)


def decide(item: MemoryItem, signals: Signals, now: datetime) -> Action | None:
    # Do not silently repeat an automatic edit that the user just reversed.
    action = _propose(item, signals, now)
    return None if action == signals.reverted else action


def _propose(item: MemoryItem, signals: Signals, now: datetime) -> Action | None:
    if item.status == "deleted":
        return "purge" if item.updated_at <= now - timedelta(days=30) else None
    if item.status == "archived":
        return None
    last = max(
        item.created_at, item.last_used_at or item.created_at, item.statement_at or item.created_at
    )
    if item.status == "active" and (
        (item.valid_until is not None and item.valid_until <= now)
        or (item.kind == "todo" and last <= now - timedelta(days=30))
    ):
        return "expire"
    if signals.machine_confirmed and item.status == "active" and item.tier == "confirmed":
        return "demote"
    if signals.pending_question or item.tier == "confirmed":
        return None
    # Something read elsewhere in a chat that nothing has needed for a month was not worth keeping.
    if (
        item.episode_id is not None
        and item.tier == "tentative"
        and item.use_count == 0
        and item.provenance.get("kind") != "import"
        and content_trust(item.trust, item.provenance, reader=item.owner.id) == "untrusted"
        and last <= now - timedelta(days=30)
    ):
        return "archive"
    if last <= now - timedelta(days=180):
        return "archive"
    if item.status != "active":
        return None
    if signals.successor is not None:
        return "supersede"
    if observation_decay(item, signals, now):
        return "demote"
    # Evidence never makes an external statement trusted or user-confirmed.
    if (
        item.tier == "tentative"
        and item.feedback >= 0
        and content_trust(item.trust, item.provenance, reader=item.owner.id) != "untrusted"
        and (signals.used >= 3 or signals.episodes >= 2)
    ):
        return "promote"
    if signals.recalled >= 5 and not signals.used and not signals.demoted and item.importance > 0:
        return "demote"
    return None


async def schedule_nights(
    directory: NightSchedule, queue: JobQueue, job: Job, clock: Clock
) -> None:
    if job.kind != SCHEDULE or job.owner_id is not None:
        raise ValueError("Invalid nightly scheduler")
    hour = datetime.fromisoformat(job.payload["hour"])
    after = None
    while True:
        slots = await directory.due(hour, after, job.payload.get("catch_up") == "yes")
        for night, when in slots:
            for draft in night.jobs(when):
                await queue.enqueue(draft, clock.now())
        if len(slots) < PAGE:
            return
        after = slots[-1][0].owner


async def maintain(
    store: NightStore, ctx: TenantContext, job: Job, clock: Clock, model: str | None
) -> None:
    if job.owner_id != ctx.user_id or job.kind not in (NIGHTLY, EXPIRE_QUESTIONS):
        raise ValueError("Invalid memory maintenance job")
    day = date.fromisoformat(job.payload["day"])
    match job.payload.get("maintenance_hour"):
        case None:
            night = Night(ctx.user_id, day)
        case "off":
            night = Night(ctx.user_id, day, None)
        case "5":
            night = Night(ctx.user_id, day, 5)
        case _:
            raise ValueError("Invalid memory maintenance hour")
    if job.kind == EXPIRE_QUESTIONS:
        await store.expire_questions(ctx, night, clock.now())
        return
    while not await store.step(ctx, night, clock.now(), decide, model):
        # Every page commits a cursor in the data transaction. Lost leases can replay.
        pass
