"""Single-loop duty store. Never expose mutable references to a stored task."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .duties_protocol import (
    DutyConflict,
    DutyNotFound,
    DutyResult,
    DutyTask,
    check_duty,
    check_new,
    claimed,
    finished,
    reviewed,
    verify_lease,
)
from .protocol import UnitOfWork


class InMemoryDutyStore:
    def __init__(self, bots: dict[UUID, set[UUID]]) -> None:
        self._bots = bots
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
                    self._save(
                        ctx, replace(task, status="cancelled", lease_id=None, lease_until=None)
                    )
        if bot_id is None:
            self._bindings.pop(key, None)
        else:
            self._bindings[key] = bot_id

    async def assignments(self, ctx: TenantContext) -> dict[str, UUID]:
        return {key: bot for (owner, key), bot in self._bindings.items() if owner == ctx.user_id}

    async def create(self, ctx: TenantContext, task: DutyTask) -> DutyTask:
        check_new(task)
        if self._bindings.get((ctx.user_id, task.duty)) != task.bot_id:
            raise DutyNotFound
        if task.id in self._tasks:
            raise DutyConflict
        return self._save(ctx, task)

    async def get(self, ctx: TenantContext, task_id: UUID) -> DutyTask:
        found = self._tasks.get(task_id)
        if found is None or found[0] != ctx.user_id:
            raise DutyNotFound
        return deepcopy(found[1])

    async def claim(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask:
        return self._save(ctx, claimed(await self.get(ctx, task_id), lease_id, now))

    async def check_lease(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask:
        return verify_lease(await self.get(ctx, task_id), lease_id, now)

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
