"""Transactional in-memory counterpart of the workflow ledger."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork
from .workflows_protocol import (
    Step,
    Workflow,
    WorkflowConflict,
    WorkflowMissing,
    WorkflowRun,
    wake,
    workflow_event,
)


class InMemoryWorkflowStore:
    def __init__(self, events: InMemoryEventLog) -> None:
        self.events = events
        self.private: dict[tuple[UUID, UUID], JsonObject] = {}
        self.items: dict[tuple[UUID, UUID], Workflow] = {}
        self.runs: dict[tuple[UUID, UUID], WorkflowRun] = {}
        self.reviews: dict[tuple[UUID, UUID, UUID], tuple[str, datetime]] = {}
        self.records: dict[tuple[UUID, UUID], JsonObject] = {}
        self.tokens: dict[tuple[UUID, UUID], int] = {}
        self.jobs: list[JobDraft] = []
        self.inactive: set[UUID] = set()

    @asynccontextmanager
    async def unit(
        self, ctx: TenantContext, work: UnitOfWork | None = None
    ) -> AsyncIterator[UnitOfWork]:
        if work:
            yield self.events._check_unit(ctx, work)
        else:
            async with self.events.unit_of_work(ctx) as unit:
                yield unit

    def _write[K, V](
        self, ctx: TenantContext, work: UnitOfWork, table: dict[K, V], key: K, value: V
    ) -> None:
        unit = self.events._check_unit(ctx, work)
        if key in table:
            previous = table[key]
            unit.undo.append(lambda: table.__setitem__(key, previous))
        else:
            unit.undo.append(lambda: table.__delitem__(key))
        table[key] = deepcopy(value)

    async def define(self, ctx: TenantContext, item: Workflow, work: UnitOfWork) -> None:
        key = (ctx.user_id, item.id)
        old = self.items.get(key)
        if item.version != (old.version + 1 if old else 1) or (old and old.deleted_at):
            raise WorkflowConflict
        self._write(ctx, work, self.items, key, item)
        kind = (
            "workflow.deleted"
            if item.deleted_at
            else "workflow.updated"
            if old
            else "workflow.created"
        )
        await self.events.append(ctx, workflow_event(ctx, item.id, kind), uow=work)

    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Workflow | None:
        if work:
            self.events._check_unit(ctx, work)
        item = self.items.get((ctx.user_id, key))
        return deepcopy(item) if item and not item.deleted_at else None

    async def definitions(
        self, ctx: TenantContext, after: UUID | None = None, limit: int = 100
    ) -> list[Workflow]:
        return [
            deepcopy(item)
            for (user, key), item in sorted(self.items.items())
            if user == ctx.user_id and (after is None or key > after) and item.deleted_at is None
        ][: min(200, max(1, limit))]

    async def run(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> WorkflowRun | None:
        if work:
            self.events._check_unit(ctx, work)
        run = deepcopy(self.runs.get((ctx.user_id, key)))
        if run is not None:
            return replace(run, spent_tokens=self.tokens.get((ctx.user_id, key), run.spent_tokens))
        return None

    async def persist(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        changed: list[Step],
        now: datetime,
        work: UnitOfWork,
    ) -> None:
        key = (ctx.user_id, run.id)
        old = self.runs.get(key)
        if (
            (ctx.user_id, run.workflow_id) not in self.items
            or run.revision != (old.revision + 1 if old else 1)
            or (old and old.ended_at)
        ):
            raise WorkflowConflict
        self._write(ctx, work, self.runs, key, run)
        if not old:
            await self.events.append(
                ctx, workflow_event(ctx, run.workflow_id, "workflow.run_started", run), uow=work
            )
        for step in changed:
            if step.input:
                self._write(ctx, work, self.private, (ctx.user_id, step.id), step.input)
            await self.events.append(
                ctx,
                workflow_event(ctx, run.workflow_id, "workflow.step_changed", run, step),
                uow=work,
            )
        if run.ended_at:
            await self.events.append(
                ctx, workflow_event(ctx, run.workflow_id, "workflow.run_ended", run), uow=work
            )
        elif run.wake_at:
            self.jobs.append(wake(ctx, run))
            self.events._check_unit(ctx, work).undo.append(lambda: self.jobs.__delitem__(-1))

    async def active(self, ctx: TenantContext, work: UnitOfWork) -> bool:
        self.events._check_unit(ctx, work)
        return ctx.user_id not in self.inactive

    async def read(self, ctx: TenantContext, key: UUID, name: str, work: UnitOfWork) -> JsonValue:
        self.events._check_unit(ctx, work)
        try:
            return self.records[ctx.user_id, key][name]
        except KeyError:
            raise WorkflowMissing from None

    async def review(
        self,
        ctx: TenantContext,
        key: UUID,
        run_id: UUID,
        bot_id: UUID,
        node: str,
        summary: str,
        expires: datetime,
        now: datetime,
        work: UnitOfWork,
    ) -> None:
        if (ctx.user_id, run_id) not in self.runs:
            raise WorkflowMissing
        self._write(ctx, work, self.reviews, (ctx.user_id, run_id, key), ("pending", expires))

    async def decision(
        self,
        ctx: TenantContext,
        key: UUID,
        run_id: UUID,
        now: datetime,
        work: UnitOfWork,
        *,
        cancel: bool = False,
    ) -> str:
        index = (ctx.user_id, run_id, key)
        if index not in self.reviews:
            return "missing"
        status, expires = self.reviews[index]
        if status == "pending" and (cancel or expires <= now):
            status = "cancelled" if cancel else "expired"
            self._write(ctx, work, self.reviews, index, (status, expires))
        return status

    async def input_for(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        for (owner, _), run in self.runs.items():
            if owner == ctx.user_id:
                for step in run.steps:
                    if step.task_id == task_id:
                        return deepcopy(self.private[ctx.user_id, step.id])
        return None

    async def notice(self, ctx: TenantContext, key: UUID) -> str | None:
        for (owner, _), run in self.runs.items():
            if owner == ctx.user_id:
                for step in run.steps:
                    if step.id == key and step.kind == "notify" and step.status == "done":
                        return str(self.private[ctx.user_id, step.id]["text"])
        return None
