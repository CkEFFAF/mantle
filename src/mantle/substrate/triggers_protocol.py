"""Atomic storage boundary for owner-defined automation."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import Event, EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type TriggerKind = Literal["manual", "schedule", "event", "absence", "webhook"]
type Outcome = Literal["queued", "done", "failed", "cancelled", "skipped"]


class TriggerMissing(LookupError):
    pass


class TriggerConflict(ValueError):
    pass


class HookLimited(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Trigger:
    id: UUID
    bot_id: UUID
    name: str
    kind: TriggerKind
    spec: JsonObject = field(repr=False)
    task_template: JsonObject = field(repr=False)
    enabled: bool
    next_fire_at: datetime | None
    created_at: datetime
    updated_at: datetime
    armed_at: datetime
    version: int = 1
    fire_count: int = 0
    failure_streak: int = 0
    last_fired_at: datetime | None = None
    last_result: Outcome | None = None
    webhook_secret_hash: bytes | None = field(default=None, repr=False)
    hook_hits: tuple[datetime, ...] = field(default=(), repr=False)
    deleted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Fire:
    trigger_id: UUID
    dedupe_key: str
    fired_at: datetime
    task_id: UUID | None
    outcome: Outcome
    generation: int


def trigger_event(
    ctx: TenantContext, item: Trigger, kind: str, fire: Fire | None = None
) -> EventDraft:
    payload: JsonObject = {
        "user_id": str(ctx.user_id),
        "trigger_id": str(item.id),
        "bot_id": str(item.bot_id),
    }
    if fire:
        payload["outcome"] = fire.outcome
        if fire.task_id:
            payload["task_id"] = str(fire.task_id)
    return EventDraft(
        Owner.user(ctx.user_id), EventActor("system", None, "internal"), kind, payload
    )


class TriggerStore(Protocol):
    def unit(
        self, ctx: TenantContext, work: UnitOfWork | None = None
    ) -> AbstractAsyncContextManager[UnitOfWork]:
        """Join the caller transaction or open a tenant-scoped transaction."""

    async def create(self, ctx: TenantContext, item: Trigger, work: UnitOfWork) -> None:
        """Persist the definition and its creation event atomically."""

    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Trigger | None:
        """An active transaction also locks the definition through receipt and task creation."""

    async def list_triggers(
        self,
        ctx: TenantContext,
        *,
        bot: UUID | None = None,
        event_type: str | None = None,
        after: UUID | None = None,
        limit: int = 100,
    ) -> list[Trigger]:
        """Return a stable ID page. Event filters select enabled subscriptions only."""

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
        """Persist state and any associated event or notification in the same transaction."""

    async def history(self, ctx: TenantContext, key: UUID, limit: int = 50) -> list[Fire]:
        """List the latest occurrences without their private inputs."""

    async def previous(
        self, ctx: TenantContext, key: UUID, token: str, work: UnitOfWork
    ) -> Fire | None:
        """Look up a deduplication key while holding the definition lock."""

    async def receipt(self, ctx: TenantContext, task_id: UUID) -> Fire | None:
        """Find the occurrence that created a task, even after its trigger is deleted."""

    async def record(
        self, ctx: TenantContext, fire: Fire, context: JsonObject | None, work: UnitOfWork
    ) -> None:
        """Bind the task to the occurrence and store its private input once."""

    async def complete(self, ctx: TenantContext, fire: Fire, work: UnitOfWork) -> bool:
        """Settle a queued occurrence once. Return false for a replay or mismatch."""

    async def input_for(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        """Return the private input bound to the requesting owner and task."""

    async def owner_active(self, ctx: TenantContext, work: UnitOfWork) -> bool:
        """Check the owner under a lock that prevents concurrent account suspension."""

    async def window_ready(
        self, ctx: TenantContext, key: UUID, slot: datetime, now: datetime, work: UnitOfWork
    ) -> bool:
        """Defer absence decisions until prior event writers have finished."""

    async def window(
        self,
        ctx: TenantContext,
        kind: str,
        start: datetime,
        end: datetime,
        after: int,
        work: UnitOfWork,
    ) -> list[Event]:
        """Read an owner event page in the half-open observation window."""
