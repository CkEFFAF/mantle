"""One-shot, owner-confirmed wake-ups of a project bot."""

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

REMINDER_WAKE = "bot.reminder.wake"
REMINDER_TOKENS = 5000
type ReminderStatus = Literal[
    "pending", "scheduled", "cancelled", "dispatched", "budget_exceeded", "failed"
]
type ReminderDecision = Literal["confirm", "cancel"]


@dataclass(frozen=True, slots=True)
class Reminder:
    id: UUID
    scope_id: str
    bot_id: UUID
    run_id: UUID
    due_at: datetime
    note: str = field(repr=False)
    context_refs: tuple[UUID, ...]
    created_at: datetime
    status: ReminderStatus = "pending"
    version: int = 1
    task_id: UUID | None = None
    task_status: str | None = None
    advice: str | None = field(default=None, repr=False)
    # Only the request fingerprint uses the original interval. A retried
    # relative-time proposal must not move the original deadline.
    after: int | None = field(default=None, repr=False, compare=False)


def fingerprint(ctx: TenantContext, draft: Reminder) -> str:
    check_project(ctx, draft.scope_id)
    if (
        draft.status != "pending"
        or draft.version != 1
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
    return operation_fingerprint(
        {
            "project": draft.scope_id,
            "bot": str(draft.bot_id),
            "when": draft.after if draft.after is not None else due.isoformat(),
            "note": draft.note,
            "refs": [str(key) for key in draft.context_refs],
        }
    )


def decide_reminder(
    row: Reminder, decision: ReminderDecision, expected: int, now: datetime
) -> Reminder:
    if expected != row.version:
        raise DutyConflict
    if decision == "confirm" and row.status == "pending" and now < row.due_at:
        return replace(row, status="scheduled", version=expected + 1)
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


def reminder_task(row: Reminder, task_id: UUID, bot_scope: str, now: datetime) -> DutyTask:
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
        self, ctx: TenantContext, reminder_id: UUID, task_id: UUID, now: datetime
    ) -> None: ...
