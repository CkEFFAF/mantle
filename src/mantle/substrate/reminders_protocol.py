"""One-shot wake-ups a project bot sets for itself (m32 §0.4).

A bot schedules a reminder directly (native tool or local agent through the SDK). At the due time
the server posts a wake-up into the chat the reminder came from and gives the bot a normal task
there, so it continues with its usual tools. The owner can cancel any reminder. Already confirmed
0080 reminders still dispatch as advice duties.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .device_access_protocol import operation_fingerprint
from .duties_protocol import REMIND as REMIND
from .duties_protocol import DutyConflict, DutyTask, check_project
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork
from .run_limits_protocol import RANGES

REMINDER_WAKE = "bot.reminder.wake"
REMINDER_TOKENS = 5000
# Wake-ups per project in a rolling 24 hours. Beyond it the reminder is marked budget_exceeded.
# This is the default; the owner may set another (run_limits).
WAKE_LIMIT = RANGES["wakes"].default
type ReminderOrigin = Literal["tool", "sdk"]
type ReminderStatus = Literal[
    "pending", "scheduled", "cancelled", "dispatched", "budget_exceeded", "failed"
]
# Bots schedule directly since 0091; the owner's only decision is to cancel.
type ReminderDecision = Literal["cancel"]


@dataclass(frozen=True, slots=True)
class Reminder:
    id: UUID
    scope_id: str
    bot_id: UUID
    run_id: UUID | None
    due_at: datetime
    note: str = field(repr=False)
    context_refs: tuple[UUID, ...]
    created_at: datetime
    status: ReminderStatus = "scheduled"
    version: int = 1
    task_id: UUID | None = None
    task_status: str | None = None
    advice: str | None = field(default=None, repr=False)
    conversation_id: UUID | None = None
    origin: ReminderOrigin = "tool"
    dispatched_at: datetime | None = None
    # Only the request fingerprint uses the original interval. A retried
    # relative-time proposal must not move the original deadline.
    after: int | None = field(default=None, repr=False, compare=False)


def fingerprint(ctx: TenantContext, draft: Reminder) -> str:
    check_project(ctx, draft.scope_id)
    if (
        draft.status != "scheduled"
        or draft.version != 1
        or draft.conversation_id is None
        or (draft.origin == "tool") != (draft.run_id is not None)
        or draft.task_id is not None
        or draft.task_status is not None
        or draft.advice is not None
        or not draft.note.strip()
        or "\x00" in draft.note
        or len(draft.note) > 600
        or len(draft.note.encode("utf8")) > 1800
        or len(draft.context_refs) > 8
        or len(set(draft.context_refs)) != len(draft.context_refs)
        or draft.due_at.utcoffset() is None
        or draft.created_at.utcoffset() is None
    ):
        raise DutyConflict
    due = draft.due_at.astimezone(UTC)
    delay = due - draft.created_at.astimezone(UTC)
    if not timedelta(0) < delay <= timedelta(days=30) or (
        draft.after is not None
        and (type(draft.after) is not int or delay.total_seconds() != draft.after)
    ):
        raise DutyConflict
    when: int | str = draft.after if draft.after is not None else due.isoformat()
    if draft.origin == "sdk" and draft.after is not None:
        # Keep the requested interval as part of the identity. Distinct delays can
        # land in the same minute, just as distinct absolute times can.
        minute = draft.created_at.astimezone(UTC).replace(second=0, microsecond=0)
        when = f"{minute.isoformat()}+{draft.after}"
    return operation_fingerprint(
        {
            "project": draft.scope_id,
            "bot": str(draft.bot_id),
            "chat": str(draft.conversation_id),
            "when": when,
            "note": draft.note,
            "refs": [str(key) for key in draft.context_refs],
        }
    )


def decide_reminder(
    row: Reminder, decision: ReminderDecision, expected: int, now: datetime
) -> Reminder:
    if expected != row.version:
        raise DutyConflict
    if decision == "cancel" and row.status in ("pending", "scheduled"):
        return replace(row, status="cancelled", version=expected + 1)
    raise DutyConflict


def reminder_job(ctx: TenantContext, row: Reminder) -> JobDraft:
    return JobDraft(
        "background",
        REMINDER_WAKE,
        row.due_at,
        f"{REMINDER_WAKE}:{ctx.user_id}:{row.id}",
        ctx.user_id,
        {"reminder_id": str(row.id)},
    )


def legacy_reminder_task(row: Reminder, task_id: UUID, bot_scope: str, now: datetime) -> DutyTask:
    return DutyTask(
        task_id,
        row.bot_id,
        REMIND,
        {"project": row.scope_id, "reminder_id": str(row.id)},
        {
            "version": 1,
            "reserved_tokens": REMINDER_TOKENS,
            "note": row.note,
            "context_refs": [str(key) for key in row.context_refs],
        },
        now,
        scope_id=bot_scope,
        description="科研自提醒 · 待核验",
    )


def wake_text(row: Reminder) -> tuple[str, str]:
    """The chat message (server-written) and the task brief (the bot's own note)."""
    refs = "、".join(str(key) for key in row.context_refs)
    message = (
        f"【自提醒到期】你在 {row.created_at:%Y-%m-%d %H:%M} UTC 给自己设的提醒到了"
        f"（提醒 {row.id}）。读一下提醒内容和相关运行，按项目手册继续；需要时可以再设提醒。"
    )
    brief = f"你之前写给自己的提醒：\n{row.note}"
    if refs:
        brief += f"\n相关运行：{refs}（python -m mantle_sdk run show <运行id>）"
    return message, brief


# Posts the wake-up and creates the bot's task inside the store's unit of work. Returns False
# when the chat can no longer take it (archived, bot removed); nothing may be written then.
type Deliver = Callable[[Reminder, UnitOfWork | None], Awaitable[bool]]


class ReminderStore(Protocol):
    async def propose(
        self,
        ctx: TenantContext,
        draft: Reminder,
        *,
        lease_epoch: int,
        bot_version: int,
        work: UnitOfWork | None = None,
    ) -> Reminder: ...
    async def schedule(
        self, ctx: TenantContext, draft: Reminder, *, work: UnitOfWork | None = None
    ) -> Reminder: ...
    async def reminders(self, ctx: TenantContext, scope: str, bot_id: UUID) -> list[Reminder]: ...
    async def decide(
        self,
        ctx: TenantContext,
        scope: str,
        reminder_id: UUID,
        decision: ReminderDecision,
        expected: int,
        now: datetime,
    ) -> Reminder: ...
    async def wake(
        self,
        ctx: TenantContext,
        reminder_id: UUID,
        task_id: UUID,
        now: datetime,
        deliver: Deliver | None = None,
    ) -> None: ...
