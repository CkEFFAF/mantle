"""Task lifecycle: queue, start within concurrency limits, pause, resume, cancel (m22)."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.tasks_protocol import (
    Run,
    Steering,
    Task,
    TaskDraft,
    TaskNotFound,
    TaskStore,
    Transition,
)

USER_LIMIT = 10
type Started = Callable[[TenantContext, Run], Awaitable[None]]


class TaskService:
    def __init__(
        self,
        store: TaskStore,
        clock: Clock,
        ids: IdSource,
        *,
        user_limit: int = USER_LIMIT,
        on_started: Started | None = None,
        eager_start: bool = True,
    ) -> None:
        self._store = store
        self._clock = clock
        self._ids = ids
        self._user_limit = user_limit
        self.on_started = on_started
        self._eager_start = eager_start

    async def fill(self, ctx: TenantContext, bot_id: UUID) -> list[Run]:
        """Start queued tasks of the bot while it and the user have free slots."""
        started = []
        while (run := await self.start_next(ctx, bot_id)) is not None:
            started.append(run)
        return started

    async def start_next(self, ctx: TenantContext, bot_id: UUID) -> Run | None:
        run = await self._store.start_next(
            ctx, bot_id, self._ids(), self._clock.now(), user_limit=self._user_limit
        )
        if run is not None and self.on_started is not None:
            await self.on_started(ctx, run)
        return run

    async def create(self, ctx: TenantContext, draft: TaskDraft) -> Task:
        task = await self._store.create(ctx, draft, self._clock.now())
        if self._eager_start:
            await self.fill(ctx, task.bot_id)
        return await self._current(ctx, task.id)

    async def move(
        self,
        ctx: TenantContext,
        task_id: UUID,
        change: Transition,
        version: int | None = None,
        *,
        lease: Run | None = None,
    ) -> Task:
        """Apply a transition, then let the bot use any slot it freed."""
        task = await self._store.transition(
            ctx, task_id, change, version, self._clock.now(), lease=lease
        )
        if self._eager_start:
            await self.fill(ctx, task.bot_id)
        return await self._current(ctx, task.id)

    async def pause(self, ctx: TenantContext, task_id: UUID) -> Task:
        return await self.move(ctx, task_id, Transition("paused"))

    async def resume(self, ctx: TenantContext, task_id: UUID) -> Task:
        return await self.move(ctx, task_id, Transition("queued"))

    async def cancel(self, ctx: TenantContext, task_id: UUID) -> Task:
        return await self.move(ctx, task_id, Transition("cancelled"))

    async def steer(self, ctx: TenantContext, run_id: UUID, message_id: UUID) -> Steering:
        return await self._store.steer(
            ctx, self._ids(), run_id, "steer", message_id, self._clock.now()
        )

    async def interrupt(self, ctx: TenantContext, run_id: UUID) -> Steering:
        return await self._store.steer(
            ctx, self._ids(), run_id, "interrupt", None, self._clock.now()
        )

    async def _current(self, ctx: TenantContext, task_id: UUID) -> Task:
        task = await self._store.get(ctx, task_id)
        if task is None:
            raise TaskNotFound
        return task
