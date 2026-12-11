"""In-memory event log and outbox with commit and rollback behavior."""

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping, Set
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .event_types import validate_event_payload
from .events_protocol import (
    AccountEventType,
    Event,
    EventDraft,
    EventPosition,
    OutboxEvent,
    StreamEvent,
    account_event,
    require_event_owner,
    validate_consumer,
    validate_event_id,
    validate_page,
)
from .protocol import InvalidUnitOfWork, Owner, UnitOfWork, require_tenant


def _visible(ctx: TenantContext, owner: Owner) -> bool:
    return (
        owner.kind == "global"
        or (owner.kind == "user" and owner.id == ctx.user_id)
        or (owner.kind == "group" and owner.id in ctx.group_ids)
    )


@dataclass(slots=True)
class _MemoryUnitOfWork:
    store: "InMemoryEventLog"
    tenant: TenantContext | None
    events: list[Event] = field(default_factory=list)
    undo: list[Callable[[], None]] = field(default_factory=list)
    active: bool = True


class InMemoryEventLog:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._events: list[Event] = []
        self._next_id = 1
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def unit_of_work(self, ctx: TenantContext | None) -> AsyncIterator[_MemoryUnitOfWork]:
        async with self._unit_of_work(require_tenant(ctx)) as work:
            yield work

    @asynccontextmanager
    async def _unit_of_work(self, tenant: TenantContext | None) -> AsyncIterator[_MemoryUnitOfWork]:
        async with self._lock:
            unit = _MemoryUnitOfWork(self, tenant)
            try:
                yield unit
                self._events.extend(unit.events)
            except BaseException:
                for restore in reversed(unit.undo):
                    restore()
                raise
            finally:
                unit.active = False

    def _check_unit(self, ctx: TenantContext | None, uow: UnitOfWork) -> _MemoryUnitOfWork:
        if (
            not isinstance(uow, _MemoryUnitOfWork)
            or uow.store is not self
            or not uow.active
            or uow.tenant != ctx
        ):
            raise InvalidUnitOfWork("The unit of work must be active for this store and tenant")
        return uow

    def _append(self, unit: _MemoryUnitOfWork, event: EventDraft) -> Event:
        payload = validate_event_payload(event.type, event.payload)
        trust, provenance = event.source()
        record = Event(
            self._next_id,
            self._clock.now().astimezone(UTC),
            event.owner,
            event.actor,
            event.type,
            payload,
            event.scope_id,
            event.request_id,
            trust,
            provenance,
        )
        self._next_id += 1
        unit.events.append(record)
        return record

    def _append_account_event(
        self,
        work: _MemoryUnitOfWork,
        user_id: UUID,
        event_type: AccountEventType,
        metadata: Mapping[str, JsonValue] | None = None,
    ) -> Event:
        return self._append(
            self._check_unit(None, work), account_event(user_id, event_type, metadata)
        )

    async def append(
        self, ctx: TenantContext | None, event: EventDraft, *, uow: UnitOfWork | None = None
    ) -> Event:
        tenant = require_tenant(ctx)
        require_event_owner(tenant, event.owner)
        if uow is None:
            async with self.unit_of_work(tenant) as unit:
                return self._append(unit, event)
        return self._append(self._check_unit(tenant, uow), event)

    async def list(
        self,
        ctx: TenantContext | None,
        *,
        scope_id: str | None = None,
        types: Set[str] | None = None,
        after: int | None = None,
        limit: int = 50,
        uow: UnitOfWork | None = None,
    ) -> list[Event]:
        tenant = require_tenant(ctx)
        validate_page(after, limit)
        candidates = self._events
        if uow is not None:
            candidates = candidates + self._check_unit(tenant, uow).events
        return [
            record
            for record in candidates
            if _visible(tenant, record.owner)
            and (scope_id is None or record.scope_id == scope_id)
            and (types is None or record.type in types)
            and (after is None or record.id > after)
        ][:limit]


class InMemoryOutbox:
    def __init__(self, log: InMemoryEventLog) -> None:
        self._log = log
        self._positions: dict[str, int] = {}

    async def cursor(self, consumer: str) -> int:
        validate_consumer(consumer)
        return self._positions.get(consumer, 0)

    async def advance_cursor(self, consumer: str, event_id: int) -> int:
        validate_consumer(consumer)
        validate_event_id(event_id)
        position = max(event_id, self._positions.get(consumer, 0))
        self._positions[consumer] = position
        return position

    async def events_after(self, after: int, limit: int = 50) -> list[OutboxEvent]:
        validate_page(after, limit)
        return [
            OutboxEvent(record.id, record.owner, record.scope_id, record.type)
            for record in self._log._events
            if record.id > after
        ][:limit]

    async def watermark(self) -> EventPosition:
        # Committed in-memory events are visible at once; one transaction id covers them.
        return EventPosition(1, self._log._events[-1].id if self._log._events else 0)

    async def events_since(self, position: EventPosition, limit: int = 200) -> list[StreamEvent]:
        if not 1 <= limit <= 500:
            raise ValueError("Invalid event batch")
        return [
            StreamEvent(EventPosition(1, record.id), record)
            for record in self._log._events
            if EventPosition(1, record.id) > position
        ][:limit]
