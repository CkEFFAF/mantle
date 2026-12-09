"""In-memory tasks, runs and steering messages."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import UnitOfWork
from .tasks_protocol import (
    ACTIVE_RUN,
    TRANSITIONS,
    Run,
    RunNotFound,
    Steering,
    SteeringKind,
    Task,
    TaskChanges,
    TaskConflict,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    Transition,
    run_event,
    run_status_after,
    task_event,
)

type BotLookup = Callable[[TenantContext, UUID], tuple[int, str] | None]
"""The bot's ``(max_concurrent_runs, status)`` for its owner, or ``None``."""


class InMemoryTaskStore:
    def __init__(self, events: InMemoryEventLog, bots: BotLookup) -> None:
        self._events = events
        self._bots = bots
        self._tasks: dict[UUID, tuple[UUID, Task]] = {}
        self._runs: dict[UUID, tuple[UUID, Run]] = {}
        self._steering: dict[UUID, tuple[UUID, Steering, bool]] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _mine(self, ctx: TenantContext, task_id: UUID) -> Task | None:
        found = self._tasks.get(task_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    def _own_runs(self, ctx: TenantContext) -> list[Run]:
        return [run for owner, run in self._runs.values() if owner == ctx.user_id]

    async def create(
        self, ctx: TenantContext, draft: TaskDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Task:
        if self._bots(ctx, draft.bot_id) is None:
            raise TaskNotFound
        if draft.parent_id is not None and self._mine(ctx, draft.parent_id) is None:
            raise TaskNotFound
        if draft.scope_id is not None and not draft.scope_id.startswith(f"user:{ctx.user_id}"):
            raise TaskNotFound
        task = Task(
            id=draft.id,
            bot_id=draft.bot_id,
            scope_id=draft.scope_id,
            conversation_id=draft.conversation_id,
            title=draft.title,
            description=draft.description,
            status="queued",
            waiting_on=None,
            waiting_reason=None,
            progress={},
            priority=draft.priority,
            parent_id=draft.parent_id,
            created_by=dict(draft.created_by),
            version=1,
            created_at=now,
            updated_at=now,
        )
        async with self._work(ctx, work) as unit:
            await self._events.append(ctx, task_event(ctx, task, "task.created"), uow=unit)
            self._tasks[task.id] = (ctx.user_id, task)
            unit.undo.append(lambda: self._drop(task.id))
        return task

    def _drop(self, task_id: UUID) -> None:
        self._tasks.pop(task_id, None)

    async def get(self, ctx: TenantContext, task_id: UUID) -> Task | None:
        return self._mine(ctx, task_id)

    async def list_tasks(
        self, ctx: TenantContext, filters: TaskFilter, *, limit: int = 50
    ) -> list[Task]:
        found = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id
            and (filters.bot_id is None or task.bot_id == filters.bot_id)
            and (filters.status is None or task.status == filters.status)
            and (filters.scope_id is None or task.scope_id == filters.scope_id)
        ]
        found.sort(key=lambda t: (t.created_at, t.id), reverse=True)
        return found[: max(1, min(limit, 200))]

    async def update(
        self,
        ctx: TenantContext,
        task_id: UUID,
        changes: TaskChanges,
        expected_version: int,
        now: datetime,
    ) -> Task:
        current = self._mine(ctx, task_id)
        if current is None:
            raise TaskNotFound
        if current.version != expected_version:
            raise TaskConflict(current.version)
        task = replace(
            current,
            title=current.title if changes.title is None else changes.title,
            description=current.description if changes.description is None else changes.description,
            priority=current.priority if changes.priority is None else changes.priority,
            progress=current.progress if changes.progress is None else dict(changes.progress),
            version=current.version + 1,
            updated_at=now,
        )
        self._tasks[task_id] = (ctx.user_id, task)
        await self._events.append(ctx, task_event(ctx, task, "task.updated"))
        return task

    async def transition(
        self,
        ctx: TenantContext,
        task_id: UUID,
        change: Transition,
        expected_version: int | None,
        now: datetime,
    ) -> Task:
        current = self._mine(ctx, task_id)
        if current is None:
            raise TaskNotFound
        if expected_version is not None and current.version != expected_version:
            raise TaskConflict(current.version)
        if change.to not in TRANSITIONS[current.status]:
            raise TaskConflict(current.version, reason="transition")
        task = replace(
            current,
            status=change.to,
            waiting_on=change.waiting_on,
            waiting_reason=change.reason,
            version=current.version + 1,
            updated_at=now,
        )
        self._tasks[task_id] = (ctx.user_id, task)
        await self._events.append(ctx, task_event(ctx, task, "task.updated"))
        run_status = run_status_after(change.to, lost=change.lost)
        active = next(
            (r for r in self._own_runs(ctx) if r.task_id == task_id and r.status in ACTIVE_RUN),
            None,
        )
        if active is not None and run_status is not None:
            run = replace(
                active,
                status=run_status,
                ended_at=None if run_status in ACTIVE_RUN else now,
                summary=change.summary or active.summary,
                error_code=change.error_code or active.error_code,
            )
            self._runs[run.id] = (ctx.user_id, run)
            if run.status not in ACTIVE_RUN:
                await self._events.append(ctx, run_event(ctx, run, "run.ended"))
        return task

    async def start_next(
        self, ctx: TenantContext, bot_id: UUID, run_id: UUID, now: datetime, *, user_limit: int
    ) -> Run | None:
        bot = self._bots(ctx, bot_id)
        if bot is None or bot[1] != "active":
            return None
        active = [r for r in self._own_runs(ctx) if r.status in ACTIVE_RUN]
        if sum(r.bot_id == bot_id for r in active) >= bot[0] or len(active) >= user_limit:
            return None
        queued = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id and task.bot_id == bot_id and task.status == "queued"
        ]
        if not queued:
            return None
        task = min(queued, key=lambda t: (-t.priority, t.created_at, t.id))
        previous = [r for r in self._own_runs(ctx) if r.task_id == task.id]
        last = max(previous, key=lambda r: r.attempt, default=None)
        run = Run(
            id=run_id,
            task_id=task.id,
            bot_id=bot_id,
            attempt=1 if last is None else last.attempt + 1,
            status="running",
            lease_epoch=0 if last is None else last.lease_epoch + 1,
            checkpoint={} if last is None else dict(last.checkpoint),
            summary=None,
            error_code=None,
            started_at=now,
            ended_at=None,
        )
        self._runs[run_id] = (ctx.user_id, run)
        running = replace(
            task,
            status="running",
            waiting_on=None,
            waiting_reason=None,
            version=task.version + 1,
            updated_at=now,
        )
        self._tasks[task.id] = (ctx.user_id, running)
        await self._events.append(ctx, task_event(ctx, running, "task.updated"))
        await self._events.append(ctx, run_event(ctx, run, "run.started"))
        return run

    async def checkpoint(
        self, ctx: TenantContext, run_id: UUID, checkpoint: JsonObject, progress: JsonObject | None
    ) -> None:
        run = await self.get_run(ctx, run_id)
        if run is None or run.status not in ACTIVE_RUN:
            raise RunNotFound
        self._runs[run_id] = (ctx.user_id, replace(run, checkpoint=dict(checkpoint)))
        task = self._mine(ctx, run.task_id)
        if task is not None and progress is not None:
            self._tasks[task.id] = (ctx.user_id, replace(task, progress=dict(progress)))

    async def runs(self, ctx: TenantContext, task_id: UUID) -> list[Run]:
        return sorted(
            (r for r in self._own_runs(ctx) if r.task_id == task_id), key=lambda r: r.attempt
        )

    async def get_run(self, ctx: TenantContext, run_id: UUID) -> Run | None:
        found = self._runs.get(run_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    async def steer(
        self,
        ctx: TenantContext,
        steering_id: UUID,
        run_id: UUID,
        kind: SteeringKind,
        message_id: UUID | None,
        now: datetime,
    ) -> Steering:
        run = await self.get_run(ctx, run_id)
        if run is None or run.status not in ACTIVE_RUN:
            raise RunNotFound
        steering = Steering(steering_id, run_id, message_id, kind, now)
        self._steering[steering_id] = (ctx.user_id, steering, False)
        return steering

    async def take_steering(
        self, ctx: TenantContext, run_id: UUID, now: datetime
    ) -> list[Steering]:
        taken = [
            steering
            for owner, steering, delivered in self._steering.values()
            if owner == ctx.user_id and steering.run_id == run_id and not delivered
        ]
        for steering in taken:
            self._steering[steering.id] = (ctx.user_id, steering, True)
        return sorted(taken, key=lambda s: (s.created_at, s.id))
