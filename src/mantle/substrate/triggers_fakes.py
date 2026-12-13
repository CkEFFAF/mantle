"""In-memory trigger receipts share rollback and write serialization with tasks/events."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog
from .events_protocol import Event
from .protocol import UnitOfWork
from .triggers_protocol import Fire, Trigger, TriggerConflict, TriggerMissing, trigger_event


class InMemoryTriggerStore:
    def __init__(self, events: InMemoryEventLog) -> None:
        self.events = events
        self.items: dict[tuple[UUID, UUID], Trigger] = {}
        self.fires: dict[tuple[UUID, UUID, str], Fire] = {}
        self.contexts: dict[tuple[UUID, UUID], JsonObject] = {}

    @asynccontextmanager
    async def unit(
        self, ctx: TenantContext, work: UnitOfWork | None = None
    ) -> AsyncIterator[UnitOfWork]:
        if work is not None:
            yield self.events._check_unit(ctx, work)
        else:
            async with self.events.unit_of_work(ctx) as active:
                yield active

    async def create(self, ctx: TenantContext, item: Trigger, work: UnitOfWork) -> None:
        unit = self.events._check_unit(ctx, work)
        key = (ctx.user_id, item.id)
        if key in self.items:
            raise TriggerConflict
        self.items[key] = deepcopy(item)
        unit.undo.append(lambda: self.items.__delitem__(key))
        await self.events.append(ctx, trigger_event(ctx, item, "trigger.created"), uow=unit)

    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Trigger | None:
        if work is not None:
            self.events._check_unit(ctx, work)
        item = self.items.get((ctx.user_id, key))
        return deepcopy(item) if item and not item.deleted_at else None

    async def list_triggers(
        self,
        ctx: TenantContext,
        *,
        bot: UUID | None = None,
        event_type: str | None = None,
        after: UUID | None = None,
        limit: int = 100,
    ) -> list[Trigger]:
        items = [
            deepcopy(t)
            for (owner, key), t in sorted(self.items.items())
            if owner == ctx.user_id
            and not t.deleted_at
            and (bot is None or bot == t.bot_id)
            and (after is None or key > after)
            and (
                event_type is None
                or (t.enabled and t.kind == "event" and t.spec.get("event_type") == event_type)
            )
        ]
        return items[: max(1, min(limit, 200))]

    async def save(
        self,
        ctx: TenantContext,
        item: Trigger,
        work: UnitOfWork,
        *,
        event: str | None = None,
        fire: Fire | None = None,
        notify: bool = False,
    ) -> None:
        unit = self.events._check_unit(ctx, work)
        key = (ctx.user_id, item.id)
        previous = self.items.get(key)
        if previous is None or previous.deleted_at:
            raise TriggerMissing
        self.items[key] = deepcopy(item)
        unit.undo.append(lambda: self.items.__setitem__(key, previous))
        if event:
            await self.events.append(ctx, trigger_event(ctx, item, event, fire), uow=unit)
        if notify:
            await self.events.append(ctx, trigger_event(ctx, item, "trigger.disabled"), uow=unit)

    async def history(self, ctx: TenantContext, key: UUID, limit: int = 50) -> list[Fire]:
        rows = [f for (user, t, _), f in self.fires.items() if user == ctx.user_id and t == key]
        rows.sort(key=lambda f: f.dedupe_key)
        rows.sort(key=lambda f: f.fired_at, reverse=True)
        return rows[: max(1, min(limit, 200))]

    async def previous(
        self, ctx: TenantContext, key: UUID, token: str, work: UnitOfWork
    ) -> Fire | None:
        self.events._check_unit(ctx, work)
        return self.fires.get((ctx.user_id, key, token))

    async def receipt(self, ctx: TenantContext, task_id: UUID) -> Fire | None:
        return next(
            (
                f
                for (user, _, _), f in self.fires.items()
                if user == ctx.user_id and f.task_id == task_id
            ),
            None,
        )

    async def record(
        self, ctx: TenantContext, fire: Fire, context: JsonObject | None, work: UnitOfWork
    ) -> None:
        unit = self.events._check_unit(ctx, work)
        key = (ctx.user_id, fire.trigger_id, fire.dedupe_key)
        if not await self.get(ctx, fire.trigger_id):
            raise TriggerMissing
        if key in self.fires:
            raise TriggerConflict
        self.fires[key] = fire
        unit.undo.append(lambda: self.fires.__delitem__(key))
        if context is not None and fire.task_id:
            dest = (ctx.user_id, fire.task_id)
            self.contexts[dest] = deepcopy(context)
            unit.undo.append(lambda: self.contexts.__delitem__(dest))

    async def complete(self, ctx: TenantContext, fire: Fire, work: UnitOfWork) -> bool:
        unit = self.events._check_unit(ctx, work)
        key = (ctx.user_id, fire.trigger_id, fire.dedupe_key)
        previous = self.fires.get(key)
        if previous is None or previous.outcome != "queued" or previous.task_id != fire.task_id:
            return False
        self.fires[key] = fire
        unit.undo.append(lambda: self.fires.__setitem__(key, previous))
        return True

    async def input_for(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        return deepcopy(self.contexts.get((ctx.user_id, task_id)))

    async def owner_active(self, ctx: TenantContext, work: UnitOfWork) -> bool:
        self.events._check_unit(ctx, work)
        return True

    async def window_ready(
        self, ctx: TenantContext, key: UUID, slot: datetime, now: datetime, work: UnitOfWork
    ) -> bool:
        # The event log serializes all fake transactions under one lock.
        return await self.get(ctx, key, work=work) is not None

    async def window(
        self,
        ctx: TenantContext,
        kind: str,
        start: datetime,
        end: datetime,
        after: int,
        work: UnitOfWork,
    ) -> list[Event]:
        found: list[Event] = []
        while batch := await self.events.list(ctx, types={kind}, after=after, limit=200, uow=work):
            found.extend(
                e
                for e in batch
                if start <= e.ts < end and e.owner.id == ctx.user_id and e.owner.kind == "user"
            )
            if len(found) >= 200:
                break
            after = batch[-1].id
        return found[:200]
