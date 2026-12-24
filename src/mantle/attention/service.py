"""Delivery routing and job-to-intent mapping, independent of transports."""

from datetime import datetime
from uuid import UUID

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
from mantle.substrate.inbox_protocol import quiet_until as quiet_until
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.tasks_protocol import (
    HANDOFF_SOURCE,
    REPLY_ID,
    Task,
    TaskFilter,
    TaskStore,
)
from mantle.substrate.teams_protocol import team_members, team_of

_LABELS: dict[NoticeKind, tuple[Priority, str]] = {
    "task.done": ("normal", "Task completed"),
    "task.failed": ("high", "Task failed"),
    "task.waiting": ("high", "Task needs attention"),
    "message.question": ("high", "Choose a task"),
    "approval.requested": ("high", "Device approval needed"),
    "memory.question": ("normal", "Review a memory conflict"),
    "workflow.notice": ("normal", "Workflow update"),
    "research.notice": ("normal", "Research update"),
    "connector.tools_changed": ("normal", "Connector tools changed"),
    "learning.exam.due": ("normal", "A practice quiz is ready"),
    "review.done": ("normal", "Review finished"),
    "review.redone": ("normal", "A new version is ready"),
    "review.redo_failed": ("high", "The requested changes were not made"),
    "learning.plan.ready": ("normal", "A learning plan is ready"),
    "trigger.disabled": ("high", "Trigger disabled after five failures"),
}


async def _left_to_team(tasks: TaskStore, ctx: TenantContext, task: Task) -> bool:
    """Not news yet: a member's part goes to the lead, and the lead still waits for others."""
    if not team_members(task) or task.conversation_id is None:
        return False
    rows = await tasks.list_tasks(ctx, TaskFilter(conversation_id=task.conversation_id), limit=200)
    team = team_of(rows, task)
    if team is None or team.stopped:
        return False
    return task.bot_id != team.lead or (team.open and task.status == "done")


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
    def __init__(self, store: InboxStore, clock: Clock, ids: IdSource, *, external: bool = False):
        self.external = external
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
            if not self.external or intent.priority == "low":
                return None
            delivery = Delivery(in_app=False, digest=False)
        now = self.clock.now()
        until = None
        if night_policy == "quiet" or intent.priority != "urgent":
            if delivery.in_app or self.external or night_policy != "normal":
                until = night_until(now, prefs.quiet_hours, night_policy)
                if intent.priority != "urgent":
                    settings = await self.store.workspace_settings(ctx, intent.source)
                    if settings.quiet_hours is not None:
                        override = quiet_until(now, settings.quiet_hours)
                        # An explicit Bot night policy is an extra restriction, even if
                        # a workspace overrides the user's ordinary quiet hours.
                        if night_policy == "normal" or not until or (override and override > until):
                            until = override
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
        body = ""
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
            if task.status in ("done", "failed") and await _left_to_team(tasks, ctx, task):
                return False
            if task.status == "done":
                made = task.created_by
                if made.get("source") == HANDOFF_SOURCE and made.get(REPLY_ID):
                    # A part one bot did for another, who reports the whole. Without a report
                    # back nobody else would say that it is done.
                    return False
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
            body = workflow_text
            source = NoticeSource(workflow_step_id=target, event_id=event_id)
        elif entity == "connector":
            kind = "connector.tools_changed"
            body = "Review the updated tools in connector settings before enabling them."
            source = NoticeSource(connector_change_id=target)
        elif entity == "learning":
            kind = "learning.exam.due"
            source = NoticeSource(exam_plan_id=target, event_id=event_id)
        elif entity == "review":
            kind = "review.done"
            source = NoticeSource(review_id=target)
        elif entity == "redone":
            failed = job.payload.get("status") == "failed"
            kind = "review.redo_failed" if failed else "review.redone"
            source = NoticeSource(review_id=UUID(job.payload["review"]))
        elif entity == "plan":
            kind = "learning.plan.ready"
            source = NoticeSource(task_id=target)
        elif entity == "research":
            kind = "research.notice"
            body = "A research rule has an update. Review it in your research workspace."
            source = NoticeSource(research_firing_id=target)
        elif entity == "trigger":
            kind = "trigger.disabled"
            body = f"Trigger {target}"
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
            body=body,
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
