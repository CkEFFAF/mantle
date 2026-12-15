"""Delivery routing and job-to-intent mapping, independent of transports."""

from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotStore, NightPolicy
from mantle.substrate.conversations_protocol import ConversationStore
from mantle.substrate.device_access_protocol import DeviceAccessStore
from mantle.substrate.inbox_protocol import (
    DELIVER,
    PRIORITIES,
    Delivery,
    InboxStore,
    Intent,
    Notice,
    NoticeKind,
    NoticeSource,
    Preferences,
    Priority,
    QuietHours,
)
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.tasks_protocol import TaskStore

_LABELS: dict[NoticeKind, tuple[Priority, str]] = {
    "task.done": ("normal", "Task completed"),
    "task.failed": ("high", "Task failed"),
    "task.waiting": ("high", "Task needs attention"),
    "message.question": ("high", "Choose a task"),
    "approval.requested": ("high", "Device approval needed"),
    "memory.question": ("normal", "Review a memory conflict"),
    "workflow.notice": ("normal", "Workflow update"),
    "trigger.disabled": ("high", "Trigger disabled after five failures"),
}


def quiet_until(now: datetime, hours: QuietHours) -> datetime | None:
    if not hours.enabled:
        return None
    zone = ZoneInfo(hours.time_zone)
    local = now.astimezone(zone)
    start_hour, start_min = map(int, hours.start.split(":"))
    end_hour, end_min = map(int, hours.end.split(":"))
    # Compare actual instants. Wall times can disappear or occur twice.
    # Start on the first fold and use the later end, including a spring gap.
    for day in (local, local - timedelta(days=1)):
        start = day.replace(hour=start_hour, minute=start_min, second=0, microsecond=0, fold=0)
        end_day = day + timedelta(days=int(hours.start > hours.end))
        end = end_day.replace(hour=end_hour, minute=end_min, second=0, microsecond=0, fold=0)
        until = max(end.astimezone(UTC), end.replace(fold=1).astimezone(UTC))
        if start.astimezone(UTC) <= now.astimezone(UTC) < until:
            return until
    return None


def night_until(now: datetime, hours: QuietHours, policy: NightPolicy) -> datetime | None:
    if policy != "normal" and not hours.enabled:
        hours = QuietHours(enabled=True, time_zone=hours.time_zone)
    return quiet_until(now, hours)


def route(intent: Intent, prefs: Preferences, rules: JsonObject) -> Delivery | None:
    rule = rules.get(intent.kind)
    channels = rule.get(intent.priority) if isinstance(rule, dict) else None
    live = (
        intent.priority != "low"
        and prefs.channels.in_app
        and PRIORITIES.index(intent.priority) >= PRIORITIES.index(prefs.channels.minimum)
    )
    if isinstance(channels, list):
        live = live and "in_app" in channels
    if live:
        return Delivery(in_app=True, digest=False)
    if prefs.digest.enabled and (not isinstance(channels, list) or "digest" in channels):
        return Delivery(in_app=False, digest=True)
    return None


class Attention:
    def __init__(self, store: InboxStore, clock: Clock, ids: IdSource):
        self.store = store
        self.clock = clock
        self.ids = ids

    async def notify(
        self,
        ctx: TenantContext,
        intent: Intent,
        *,
        rules: JsonObject | None = None,
        night_policy: NightPolicy = "normal",
    ) -> Notice | None:
        item = await self._prepare(ctx, intent, rules, night_policy)
        return await self.store.deliver(ctx, item) if item is not None else None

    async def _prepare(
        self,
        ctx: TenantContext,
        intent: Intent,
        rules: JsonObject | None,
        night_policy: NightPolicy,
    ) -> Notice | None:
        prefs = await self.store.preferences(ctx)
        delivery = route(intent, prefs, rules or {})
        if delivery is None:
            return None
        now = self.clock.now()
        until = None
        if night_policy == "quiet" or intent.priority != "urgent":
            if delivery.in_app or night_policy != "normal":
                until = night_until(now, prefs.quiet_hours, night_policy)
        if (
            until
            and night_policy != "normal"
            and intent.kind
            in ("approval.requested", "message.question", "task.waiting", "memory.question")
        ):
            rule = (rules or {}).get(intent.kind)
            channels = rule.get(intent.priority) if isinstance(rule, dict) else None
            if prefs.digest.enabled and (not isinstance(channels, list) or "digest" in channels):
                delivery = Delivery(in_app=delivery.in_app, digest=True)
        return Notice(
            **intent.model_dump(),
            id=self.ids(),
            link=intent.destination,
            dedupe_key=intent.key,
            delivered=delivery,
            created_at=now,
            updated_at=now,
            snoozed_until=until,
        )

    async def consume(
        self,
        ctx: TenantContext,
        job: Job,
        *,
        tasks: TaskStore,
        bots: BotStore,
        conversations: ConversationStore,
        access: DeviceAccessStore,
        workflow_text: str | None = None,
    ) -> bool:
        """True means the store already completed the job in the delivery transaction."""
        if job.owner_id != ctx.user_id or job.kind != DELIVER:
            raise ValueError("Wrong notification owner")
        target = UUID(job.payload["target"])
        entity = job.payload["source"]
        event_id = int(job.payload["event_id"]) if job.payload.get("event_id") else None
        now = self.clock.now()
        if job.payload.get("closed"):
            prefix = {
                "task": "task.waiting",
                "memory": "memory.question",
                "message": "message.question",
                "approval": "approval.requested",
            }[entity]
            if entity == "task" and event_id is None:
                raise ValueError("Missing task event")
            await self.store.resolve(
                ctx,
                f"{prefix}:{target}",
                now,
                through_event=event_id if entity == "task" else None,
                job=job,
            )
            return True
        kind: NoticeKind
        bot_action = False
        if entity == "task":
            if event_id is None:
                raise ValueError("Missing task event")
            task = await tasks.get(ctx, target)
            if (
                not task
                or task.status != job.payload.get("status")
                or task.waiting_on != job.payload.get("waiting_on")
            ):
                return False
            if task.status == "done":
                kind = "task.done"
            elif task.status == "failed":
                kind = "task.failed"
            elif task.status == "waiting" and task.waiting_on != "approval":
                kind = "task.waiting"
            else:
                return False
            source = NoticeSource(
                task_id=target,
                bot_id=task.bot_id,
                conversation_id=task.conversation_id,
                event_id=event_id,
            )
        elif entity == "message":
            message = await conversations.get_message(ctx, target)
            if (
                not message
                or message.status != "complete"
                or message.author_kind != "bot"
                or message.provenance.get("routing") != "ask"
                or not message.content
                or message.content[0].get("type") != "choice"
                or message.content[0].get("answered")
            ):
                return False
            kind = "message.question"
            source = NoticeSource(
                message_id=target,
                bot_id=message.author_id,
                conversation_id=message.conversation_id,
                event_id=event_id,
            )
        elif entity == "workflow":
            if not workflow_text:
                return False
            kind = "workflow.notice"
            source = NoticeSource(workflow_step_id=target, event_id=event_id)
        elif entity == "trigger":
            kind = "trigger.disabled"
            source = NoticeSource(trigger_id=target, event_id=event_id)
        elif entity == "approval":
            approval = await access.get(ctx, target)
            if not approval or approval.status != "pending":
                return False
            kind = "approval.requested"
            bot_action = approval.review is not None
            source = NoticeSource(
                approval_id=target, bot_id=approval.bot_id, task_id=approval.task_id
            )
        elif entity == "memory":
            kind = "memory.question"
            source = NoticeSource(question_id=target)
        else:
            raise ValueError("Unknown notification source")
        priority, title = _LABELS[kind]
        if bot_action:
            title = "Bot approval needed"
        intent = Intent(
            kind=kind,
            priority=priority,
            title=title,
            body=f"Trigger {target}" if entity == "trigger" else (workflow_text or ""),
            source=source,
        )
        bot = await bots.get(ctx, source.bot_id) if source.bot_id else None
        item = await self._prepare(
            ctx, intent, bot.notify if bot else None, bot.night_policy if bot else "normal"
        )
        if item is None:
            return False
        # The transaction either settles the current lease (including a stale
        # target) or discovers it has been lost. Never acknowledge it twice.
        await self.store.deliver(ctx, item, job=job)
        return True
