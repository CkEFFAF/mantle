"""Conversation-free bot duties (0007 §3)."""

import re
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_events_protocol import FINGERPRINT
from .research_protocol import InvalidResearch, check_scope

type DutyStatus = Literal["queued", "running", "waiting", "failed", "cancelled", "done"]
type ExecutionMode = Literal["local_agent", "device_offline", "agent_missing", "quota_exhausted"]
type DutyResult = Literal["done", "failed", "waiting"]
LEASE_TTL = timedelta(hours=24)
DUTY_RUN = "duty.run"
REWRITE = "learning.rewrite"
REDOES = frozenset((REWRITE, "learning.visual", "learning.questions"))
"""Duties that change what the owner sent back."""


class DutyNotFound(LookupError):
    pass


class DutyConflict(ValueError):
    pass


class DutyBudgetExceeded(DutyConflict):
    """The rolling research project allowance has been exhausted."""


class DutyDuplicate(DutyConflict):
    """This event or fingerprint has already caused a diagnostic task."""


DIAGNOSE = "research.diagnose"
REMIND = "bot.remind"
OPINION = "review.opinion"
"""One viewpoint of a review council (0018). The owner names the bot each time."""
PLAN = "learning.plan"
"""Sources, points and an outline a bot gathered for a learning space (0020)."""
DIAGNOSIS_COOLDOWN = timedelta(hours=1)
DIAGNOSIS_WINDOW = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class DiagnosisRequest:
    project: str
    event_id: UUID
    run_id: UUID | None
    fingerprint: str | None
    tokens: int


def check_project(ctx: TenantContext, scope: str) -> None:
    try:
        check_scope(ctx, scope)
    except InvalidResearch:
        raise DutyNotFound from None


def _target(key: object) -> UUID:
    if not isinstance(key, str):
        raise DutyNotFound
    try:
        value = UUID(key)
    except ValueError:
        raise DutyNotFound from None
    if str(value) != key:
        raise DutyNotFound
    return value


def check_reservation(tokens: int, *, duplicate: bool, count: int, used: int) -> None:
    if duplicate:
        raise DutyDuplicate
    if count >= 10 or used + tokens > 50_000:
        raise DutyBudgetExceeded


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
    executor: JsonObject | None = None
    changed_at: datetime | None = field(default=None, compare=False)
    """When its state last changed; for a finished one, when it ended."""


def diagnosis_request(ctx: TenantContext, task: DutyTask) -> DiagnosisRequest:
    subject = task.subject
    if set(subject) != {"event_id", "project", "run_id", "fingerprint"}:
        raise DutyNotFound
    scope = subject["project"]
    fp = subject["fingerprint"]
    if not isinstance(scope, str) or (
        fp is not None and (not isinstance(fp, str) or not FINGERPRINT.fullmatch(fp))
    ):
        raise DutyNotFound
    check_project(ctx, scope)
    tokens = task.input.get("reserved_tokens")
    if type(tokens) is not int or not 1 <= tokens <= 8000:
        raise DutyConflict
    run = subject["run_id"]
    return DiagnosisRequest(
        scope, _target(subject["event_id"]), None if run is None else _target(run), fp, tokens
    )


def check_duty(duty: str) -> None:
    # Self-reminders belong to the proposing bot and opinions to a council, never to an
    # assignable duty.
    if duty in (REMIND, OPINION) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,95}", duty):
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
        or task.executor is not None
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


def recorded(task: DutyTask, lease_id: UUID, mode: ExecutionMode, now: datetime) -> DutyTask:
    """Pin the executor before dispatch. A waiting task must never switch after local work."""
    verify_lease(task, lease_id, now)
    if task.duty in (DIAGNOSE, REMIND) or mode not in (
        "local_agent",
        "device_offline",
        "agent_missing",
        "quota_exhausted",
    ):
        raise DutyConflict
    if task.executor is not None:
        if mode == "local_agent" and task.executor.get("kind") == "local_agent":
            return task
        raise DutyConflict
    data: JsonObject = {"kind": "local_agent", "attempt": task.attempt, "at": now.isoformat()}
    if mode != "local_agent":
        data.update(kind="native", fallback_from="local_agent", reason=mode, billable=True)
    return replace(task, executor=data)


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
        only_if_idle: bool = False,
        work: UnitOfWork | None = None,
    ) -> None: ...
    async def assignments(self, ctx: TenantContext) -> dict[str, UUID]: ...
    async def create(
        self, ctx: TenantContext, task: DutyTask, *, work: UnitOfWork | None = None
    ) -> DutyTask: ...
    async def diagnoses(
        self, ctx: TenantContext, scope: str, run_id: UUID | None = None
    ) -> list[DutyTask]: ...
    async def get(self, ctx: TenantContext, task_id: UUID) -> DutyTask: ...
    async def latest(self, ctx: TenantContext, duty: str, subject: JsonObject) -> DutyTask | None:
        """The newest task of this duty for exactly this subject."""
        ...

    async def recent(self, ctx: TenantContext, duty: str, *, limit: int = 50) -> list[DutyTask]:
        """The tasks of this duty, newest first."""
        ...

    async def made(self, ctx: TenantContext, duty: str, draft_id: UUID) -> DutyTask | None:
        """The newest task of this duty that handed in this draft: who wrote it, and what was asked."""
        ...

    async def about(
        self, ctx: TenantContext, targets: Collection[UUID], *, limit: int = 200
    ) -> list[DutyTask]:
        """The newest tasks whose subject, or the chapter they are for, is one of these."""
        ...

    async def cancel(self, ctx: TenantContext, task_ids: Collection[UUID], now: datetime) -> int:
        """Stop those that are not over. What was already handed in stays."""
        ...

    async def dismiss(self, ctx: TenantContext, task_id: UUID, now: datetime) -> DutyTask:
        """The owner does not want it: work stops, a result nobody decided on counts as refused."""
        ...

    async def claim(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask: ...
    async def check_lease(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask: ...
    async def record_execution(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, mode: ExecutionMode, now: datetime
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
