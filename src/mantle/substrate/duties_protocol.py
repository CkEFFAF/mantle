"""Conversation-free bot duties (0007 §3)."""

import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type DutyStatus = Literal["queued", "running", "waiting", "failed", "cancelled", "done"]
type DutyResult = Literal["done", "failed", "waiting"]
LEASE_TTL = timedelta(hours=24)
DUTY_RUN = "duty.run"


class DutyNotFound(LookupError):
    pass


class DutyConflict(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class DutyTask:
    id: UUID
    bot_id: UUID
    duty: str
    subject: JsonObject = field(repr=False)
    input: JsonObject = field(repr=False)
    created_at: datetime
    scope_id: str | None = None
    status: DutyStatus = "queued"
    output: JsonObject | None = field(default=None, repr=False)
    lease_id: UUID | None = field(default=None, repr=False)
    lease_until: datetime | None = None
    feedback: JsonObject | None = field(default=None, repr=False)
    attempt: int = 0
    description: str = ""


def check_duty(duty: str) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,95}", duty):
        raise DutyConflict


def check_new(task: DutyTask) -> None:
    check_duty(task.duty)
    if (
        len(task.description) > 20000
        or task.status != "queued"
        or task.output is not None
        or task.lease_id is not None
        or task.lease_until is not None
        or task.feedback is not None
        or task.attempt != 0
        or not isinstance(task.subject, dict)
        or not isinstance(task.input, dict)
    ):
        raise DutyConflict


def claimed(task: DutyTask, lease_id: UUID, now: datetime) -> DutyTask:
    if task.status not in ("queued", "waiting") and not (
        task.status == "running"
        and task.lease_until is not None
        and task.lease_until <= now
        and task.lease_id != lease_id
    ):
        raise DutyConflict
    return replace(
        task,
        status="running",
        lease_id=lease_id,
        lease_until=now + LEASE_TTL,
        attempt=task.attempt + 1,
    )


def verify_lease(task: DutyTask, lease_id: UUID, now: datetime) -> DutyTask:
    if (
        task.status != "running"
        or task.lease_id != lease_id
        or task.lease_until is None
        or task.lease_until <= now
    ):
        raise DutyConflict
    return task


def finished(
    task: DutyTask, lease_id: UUID, status: DutyResult, output: JsonObject | None, now: datetime
) -> DutyTask:
    verify_lease(task, lease_id, now)
    if (
        status not in ("done", "failed", "waiting")
        or (status == "done") != (output is not None)
        or output is not None
        and not isinstance(output, dict)
    ):
        raise DutyConflict
    return replace(
        task,
        status=status,
        output=output,
        lease_id=None,
        lease_until=None,
        attempt=task.attempt - int(status == "waiting"),
    )


def reviewed(task: DutyTask, feedback: JsonObject) -> DutyTask:
    if task.status != "done" or task.feedback is not None or not isinstance(feedback, dict):
        raise DutyConflict
    return replace(task, feedback=feedback)


class DutyStore(Protocol):
    async def assign(
        self,
        ctx: TenantContext,
        duty: str,
        bot_id: UUID | None,
        now: datetime,
        *,
        only_if_empty: bool = False,
    ) -> None: ...
    async def assignments(self, ctx: TenantContext) -> dict[str, UUID]: ...
    async def create(self, ctx: TenantContext, task: DutyTask) -> DutyTask: ...
    async def get(self, ctx: TenantContext, task_id: UUID) -> DutyTask: ...
    async def claim(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask: ...
    async def check_lease(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask: ...
    async def finish(
        self,
        ctx: TenantContext,
        task_id: UUID,
        lease_id: UUID,
        status: DutyResult,
        output: JsonObject | None,
        now: datetime,
    ) -> DutyTask: ...
    async def feedback(
        self,
        ctx: TenantContext,
        task_id: UUID,
        feedback: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> DutyTask: ...
