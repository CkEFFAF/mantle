"""In-memory counterpart of the project reminder store."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .duties_fakes import InMemoryDutyStore
from .duties_protocol import DutyBudgetExceeded, DutyConflict, DutyNotFound, check_project
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork
from .reminders_protocol import (
    REMIND,
    REMINDER_TOKENS,
    WAKE_LIMIT,
    Deliver,
    Reminder,
    ReminderDecision,
    decide_reminder,
    fingerprint,
    legacy_reminder_task,
    reminder_job,
)


class InMemoryReminderStore:
    def __init__(self, duties: InMemoryDutyStore | None = None) -> None:
        self.duties = duties if duties is not None else InMemoryDutyStore({})
        self.jobs: list[JobDraft] = []
        self.refs: dict[tuple[UUID, UUID], str] = {}
        self.bots: dict[tuple[UUID, str, UUID], str] = {}
        self.granted: set[tuple[UUID, str, UUID]] = set()
        self._live: dict[tuple[UUID, UUID], tuple[str, UUID, int, int, datetime | None, UUID]] = {}
        self._rows: dict[tuple[UUID, UUID], Reminder] = {}
        self._keys: dict[tuple[UUID, UUID | None, str], UUID] = {}
        # (owner, chat) -> (project, bots) for live project chats.
        self.chats: dict[tuple[UUID, UUID], tuple[str, set[UUID]]] = {}
        self.sdk_bots: set[tuple[UUID, str, UUID]] = set()

    def chat(self, ctx: TenantContext, chat_id: UUID, scope_id: str, *bots: UUID) -> None:
        self.chats[ctx.user_id, chat_id] = (scope_id, set(bots))

    def member(
        self, ctx: TenantContext, scope_id: str, bot_id: UUID, bot_scope: str | None = None
    ) -> None:
        """An active project bot without the native tool (a local agent using the SDK)."""
        key = (ctx.user_id, scope_id, bot_id)
        self.bots[key] = bot_scope or f"user:{ctx.user_id}/agent:researcher"
        self.sdk_bots.add(key)

    def activate(
        self,
        ctx: TenantContext,
        scope_id: str,
        bot_id: UUID,
        run_id: UUID,
        lease_epoch: int,
        bot_version: int,
        lease_expires_at: datetime | None = None,
        *,
        conversation_id: UUID,
        bot_scope: str | None = None,
    ) -> None:
        self._live[ctx.user_id, run_id] = (
            scope_id,
            bot_id,
            lease_epoch,
            bot_version,
            lease_expires_at,
            conversation_id,
        )
        key = (ctx.user_id, scope_id, bot_id)
        self.bots[key] = bot_scope or f"user:{ctx.user_id}/agent:researcher"
        self.granted.add(key)

    def _allowed(self, ctx: TenantContext, row: Reminder) -> str | None:
        key = (ctx.user_id, row.scope_id, row.bot_id)
        member = key in self.granted or (row.origin == "sdk" and key in self.sdk_bots)
        if not member or any(
            self.refs.get((ctx.user_id, ref)) != row.scope_id for ref in row.context_refs
        ):
            return None
        return self.bots.get(key)

    async def _detail(self, ctx: TenantContext, row: Reminder) -> Reminder:
        if row.task_id is None:
            return row
        if row.origin == "sdk" or row.conversation_id is not None:
            return replace(row, task_status="queued")
        task = await self.duties.get(ctx, row.task_id)
        if (
            task.duty != REMIND
            or task.bot_id != row.bot_id
            or task.subject.get("project") != row.scope_id
            or task.subject.get("reminder_id") != str(row.id)
        ):
            return row
        advice = (task.output or {}).get("advice") if task.status == "done" else None
        return replace(
            row, task_status=task.status, advice=advice if isinstance(advice, str) else None
        )

    async def propose(
        self,
        ctx: TenantContext,
        draft: Reminder,
        *,
        lease_epoch: int,
        bot_version: int,
        work: UnitOfWork | None = None,
    ) -> Reminder:
        if draft.origin != "tool" or draft.run_id is None:
            raise DutyConflict
        key = fingerprint(ctx, draft)
        live = self._live.get((ctx.user_id, draft.run_id))
        if (
            live is None
            or live[:4] != (draft.scope_id, draft.bot_id, lease_epoch, bot_version)
            or (live[4] is not None and live[4] <= draft.created_at)
            or live[5] != draft.conversation_id
        ):
            raise DutyNotFound
        return self._insert(ctx, draft, key)

    async def schedule(
        self, ctx: TenantContext, draft: Reminder, *, work: UnitOfWork | None = None
    ) -> Reminder:
        if draft.origin != "sdk":
            raise DutyConflict
        return self._insert(ctx, draft, fingerprint(ctx, draft))

    def _chat_ok(self, ctx: TenantContext, row: Reminder) -> bool:
        if row.conversation_id is None:
            return False
        chat = self.chats.get((ctx.user_id, row.conversation_id))
        return chat is not None and chat[0] == row.scope_id and row.bot_id in chat[1]

    def _insert(self, ctx: TenantContext, draft: Reminder, fp: str) -> Reminder:
        if not self._allowed(ctx, draft) or not self._chat_ok(ctx, draft):
            raise DutyNotFound
        key = (ctx.user_id, draft.run_id, fp if draft.run_id else f"{draft.bot_id}:{fp}")
        if key in self._keys:
            return self._rows[ctx.user_id, self._keys[key]]
        if (
            sum(
                1
                for (owner, _), row in self._rows.items()
                if owner == ctx.user_id
                and row.scope_id == draft.scope_id
                and row.bot_id == draft.bot_id
                and (
                    row.status == "scheduled"
                    or row.status == "pending"
                    and row.due_at > draft.created_at
                )
            )
            >= 100
        ):
            raise DutyConflict
        if (ctx.user_id, draft.id) in self._rows:
            raise DutyConflict
        self._keys[key] = draft.id
        row = replace(draft, after=None)
        self._rows[ctx.user_id, row.id] = row
        self.jobs.append(reminder_job(ctx, row))
        return row

    async def reminders(self, ctx: TenantContext, scope: str, bot_id: UUID) -> list[Reminder]:
        check_project(ctx, scope)
        if (ctx.user_id, scope, bot_id) not in self.bots:
            raise DutyNotFound
        rows = sorted(
            (
                row
                for (owner, _), row in self._rows.items()
                if owner == ctx.user_id and row.scope_id == scope and row.bot_id == bot_id
            ),
            key=lambda row: (
                row.status == "scheduled",
                row.status == "pending",
                row.due_at if row.status == "pending" else row.created_at,
                row.created_at,
                row.id,
            ),
            reverse=True,
        )
        return [await self._detail(ctx, row) for row in rows[:100]]

    async def decide(
        self,
        ctx: TenantContext,
        scope: str,
        reminder_id: UUID,
        decision: ReminderDecision,
        expected: int,
        now: datetime,
    ) -> Reminder:
        check_project(ctx, scope)
        row = self._rows.get((ctx.user_id, reminder_id))
        if row is None or row.scope_id != scope:
            raise DutyNotFound
        updated = decide_reminder(row, decision, expected, now)
        self._rows[ctx.user_id, reminder_id] = updated
        return updated

    async def wake(
        self,
        ctx: TenantContext,
        reminder_id: UUID,
        task_id: UUID,
        now: datetime,
        deliver: Deliver | None = None,
    ) -> None:
        row = self._rows.get((ctx.user_id, reminder_id))
        if row is None:
            raise DutyNotFound
        if row.status != "scheduled" or now < row.due_at:
            return
        result = replace(row, version=row.version + 1, status="failed")
        scope = self._allowed(ctx, row)
        if scope is not None and row.conversation_id is None:
            try:
                self.duties._reserve(ctx, row.scope_id, now, REMINDER_TOKENS)
            except DutyBudgetExceeded:
                result = replace(result, status="budget_exceeded")
            else:
                self.duties._insert(ctx, legacy_reminder_task(row, task_id, scope, now))
                result = replace(result, status="dispatched", task_id=task_id)
        elif scope is not None and deliver is not None and self._chat_ok(ctx, row):
            since = now - timedelta(hours=24)
            recent = sum(
                1
                for (owner, _), other in self._rows.items()
                if owner == ctx.user_id
                and other.scope_id == row.scope_id
                and other.status == "dispatched"
                and other.dispatched_at is not None
                and other.dispatched_at > since
            )
            if recent >= WAKE_LIMIT:
                result = replace(result, status="budget_exceeded")
            elif await deliver(replace(row, task_id=task_id), None):
                result = replace(result, status="dispatched", task_id=task_id, dispatched_at=now)
        self._rows[ctx.user_id, row.id] = result
