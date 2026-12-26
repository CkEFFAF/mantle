"""Single-loop duty store. Never expose mutable references to a stored task."""

from collections.abc import Collection
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .duties_protocol import (
    DIAGNOSE,
    DIAGNOSIS_COOLDOWN,
    DIAGNOSIS_WINDOW,
    REMIND,
    DutyConflict,
    DutyNotFound,
    DutyResult,
    DutyTask,
    ExecutionMode,
    check_duty,
    check_new,
    check_project,
    check_reservation,
    claimed,
    diagnosis_request,
    finished,
    recorded,
    reviewed,
    verify_lease,
)
from .protocol import UnitOfWork
from .research_events_protocol import Event


class InMemoryDutyStore:
    def __init__(self, bots: dict[UUID, set[UUID]]) -> None:
        self._bots = bots
        self.events: dict[tuple[UUID, UUID], Event] = {}
        self._bindings: dict[tuple[UUID, str], UUID] = {}
        self._tasks: dict[UUID, tuple[UUID, DutyTask]] = {}

    def _save(self, ctx: TenantContext, task: DutyTask) -> DutyTask:
        self._tasks[task.id] = (ctx.user_id, deepcopy(task))
        return task

    async def assign(
        self,
        ctx: TenantContext,
        duty: str,
        bot_id: UUID | None,
        now: datetime,
        *,
        only_if_empty: bool = False,
        only_if_idle: bool = False,
        work: UnitOfWork | None = None,
    ) -> None:
        check_duty(duty)
        if bot_id is not None and bot_id not in self._bots.get(ctx.user_id, set()):
            raise DutyNotFound
        key = (ctx.user_id, duty)
        old = self._bindings.get(key)
        if old == bot_id:
            return
        if old is not None:
            if only_if_empty:
                raise DutyConflict
            for owner, task in self._tasks.values():
                if (
                    owner == ctx.user_id
                    and task.duty == duty
                    and task.bot_id == old
                    and task.status in ("queued", "waiting", "running")
                ):
                    if only_if_idle:
                        raise DutyConflict
                    self._save(
                        ctx, replace(task, status="cancelled", lease_id=None, lease_until=None)
                    )
        if bot_id is None:
            self._bindings.pop(key, None)
        else:
            self._bindings[key] = bot_id

    async def assignments(self, ctx: TenantContext) -> dict[str, UUID]:
        return {key: bot for (owner, key), bot in self._bindings.items() if owner == ctx.user_id}

    async def create(
        self, ctx: TenantContext, task: DutyTask, *, work: UnitOfWork | None = None
    ) -> DutyTask:
        check_new(task)
        if self._bindings.get((ctx.user_id, task.duty)) != task.bot_id:
            raise DutyNotFound
        if task.duty == DIAGNOSE:
            request = diagnosis_request(ctx, task)
            event = self.events.get((ctx.user_id, request.event_id))
            if event is None or (event.scope_id, event.run_id, event.fingerprint) != (
                request.project,
                request.run_id,
                request.fingerprint,
            ):
                raise DutyNotFound
            prior = self._diagnoses(ctx, request.project)
            duplicate = any(
                t.subject["event_id"] == str(request.event_id)
                or (
                    request.fingerprint is not None
                    and t.subject["fingerprint"] == request.fingerprint
                    and t.created_at > task.created_at - DIAGNOSIS_COOLDOWN
                )
                for t in prior
            )
            self._reserve(
                ctx, request.project, task.created_at, request.tokens, duplicate=duplicate
            )
        return self._insert(ctx, task)

    def _reserve(
        self, ctx: TenantContext, scope: str, now: datetime, tokens: int, *, duplicate: bool = False
    ) -> None:
        recent = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id
            and task.duty in (DIAGNOSE, REMIND)
            and task.subject["project"] == scope
            and task.created_at > now - DIAGNOSIS_WINDOW
        ]
        check_reservation(
            tokens,
            duplicate=duplicate,
            count=len(recent),
            used=sum(int(str(t.input["reserved_tokens"])) for t in recent),
        )

    def _insert(self, ctx: TenantContext, task: DutyTask) -> DutyTask:
        if task.id in self._tasks:
            raise DutyConflict
        return self._save(ctx, task)

    def _diagnoses(self, ctx: TenantContext, scope: str) -> list[DutyTask]:
        return [
            t
            for owner, t in self._tasks.values()
            if owner == ctx.user_id and t.duty == DIAGNOSE and t.subject["project"] == scope
        ]

    async def diagnoses(
        self, ctx: TenantContext, scope: str, run_id: UUID | None = None
    ) -> list[DutyTask]:
        check_project(ctx, scope)
        rows = [
            t
            for t in self._diagnoses(ctx, scope)
            if run_id is None or t.subject["run_id"] == str(run_id)
        ]
        return deepcopy(sorted(rows, key=lambda t: (t.created_at, t.id), reverse=True)[:100])

    async def get(self, ctx: TenantContext, task_id: UUID) -> DutyTask:
        found = self._tasks.get(task_id)
        if found is None or found[0] != ctx.user_id:
            raise DutyNotFound
        return deepcopy(found[1])

    async def latest(self, ctx: TenantContext, duty: str, subject: JsonObject) -> DutyTask | None:
        rows = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id and task.duty == duty and task.subject == subject
        ]
        return deepcopy(max(rows, key=lambda t: (t.created_at, t.id), default=None))

    async def recent(self, ctx: TenantContext, duty: str, *, limit: int = 50) -> list[DutyTask]:
        rows = [t for owner, t in self._tasks.values() if owner == ctx.user_id and t.duty == duty]
        rows.sort(key=lambda t: (t.created_at, t.id), reverse=True)
        return deepcopy(rows[: max(1, min(limit, 200))])

    async def made(self, ctx: TenantContext, duty: str, draft_id: UUID) -> DutyTask | None:
        rows = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id
            and task.duty == duty
            and task.output is not None
            and task.output.get("draft_id") == str(draft_id)
        ]
        return deepcopy(max(rows, key=lambda t: (t.created_at, t.id), default=None))

    async def about(
        self, ctx: TenantContext, targets: Collection[UUID], *, limit: int = 200
    ) -> list[DutyTask]:
        wanted = {str(t) for t in targets}

        def matches(task: DutyTask) -> bool:
            asked = task.input.get("request")
            chapter = asked.get("chapter_id") if isinstance(asked, dict) else None
            keys = [task.subject.get(k) for k in ("section_id", "chapter_id", "space_id")]
            return task.duty.startswith("learning.") and bool(
                wanted & {*map(str, keys), str(chapter)}
            )

        rows = [t for owner, t in self._tasks.values() if owner == ctx.user_id and matches(t)]
        rows.sort(key=lambda t: (t.created_at, t.id), reverse=True)
        return deepcopy(rows[:limit])

    async def cancel(self, ctx: TenantContext, task_ids: Collection[UUID], now: datetime) -> int:
        stopped = 0
        for key in task_ids:
            owner, task = self._tasks.get(key, (None, None))
            if (
                owner == ctx.user_id
                and task is not None
                and task.status in ("queued", "running", "waiting")
            ):
                self._save(ctx, replace(task, status="cancelled", lease_id=None, lease_until=None))
                stopped += 1
        return stopped

    async def dismiss(self, ctx: TenantContext, task_id: UUID, now: datetime) -> DutyTask:
        task = await self.get(ctx, task_id)
        if task.status == "done":
            return self._save(ctx, replace(task, feedback=task.feedback or {"decision": "reject"}))
        return self._save(ctx, replace(task, status="cancelled", lease_id=None, lease_until=None))

    async def claim(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask:
        return self._save(ctx, claimed(await self.get(ctx, task_id), lease_id, now))

    async def check_lease(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask:
        return verify_lease(await self.get(ctx, task_id), lease_id, now)

    async def record_execution(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, mode: ExecutionMode, now: datetime
    ) -> DutyTask:
        return self._save(ctx, recorded(await self.get(ctx, task_id), lease_id, mode, now))

    async def finish(
        self,
        ctx: TenantContext,
        task_id: UUID,
        lease_id: UUID,
        status: DutyResult,
        output: JsonObject | None,
        now: datetime,
    ) -> DutyTask:
        return self._save(
            ctx, finished(await self.get(ctx, task_id), lease_id, status, output, now)
        )

    async def feedback(
        self,
        ctx: TenantContext,
        task_id: UUID,
        feedback: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> DutyTask:
        return self._save(ctx, reviewed(await self.get(ctx, task_id), feedback))
