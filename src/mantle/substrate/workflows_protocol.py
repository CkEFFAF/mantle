"""Tenant-bound workflow snapshots and one durable occurrence per node visit."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .jobs_protocol import JobDraft
from .protocol import Owner, UnitOfWork

WAKE = "workflow.wake"
EXHAUSTED = "workflow.exhausted"
type RunStatus = Literal["running", "waiting", "done", "failed", "cancelled"]
type StepStatus = Literal["waiting", "done", "failed", "cancelled"]


class WorkflowMissing(LookupError):
    pass


class WorkflowConflict(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Workflow:
    id: UUID
    name: str
    version: int
    graph: JsonObject = field(repr=False)
    enabled: bool
    created_at: datetime
    updated_at: datetime
    source: Literal["user", "template", "import"] = "user"
    deleted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Step:
    id: UUID
    node_id: str
    attempt: int
    ordinal: int
    kind: str
    status: StepStatus
    started_at: datetime
    input: JsonObject = field(default_factory=dict, repr=False)
    output: JsonObject = field(default_factory=dict, repr=False)
    task_id: UUID | None = None
    approval_id: UUID | None = None
    wake_at: datetime | None = None
    ended_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WorkflowRun:
    id: UUID
    workflow_id: UUID
    workflow_version: int
    graph: JsonObject = field(repr=False)
    inputs: JsonObject = field(repr=False)
    started_at: datetime
    active_nodes: tuple[str, ...]
    wake_at: datetime | None
    max_tokens: int | None = None
    spent_tokens: int = 0
    budget_blocked: bool = False
    status: RunStatus = "running"
    revision: int = 1
    variables: JsonObject = field(default_factory=dict, repr=False)
    stop: JsonObject = field(default_factory=dict)
    ended_at: datetime | None = None
    steps: tuple[Step, ...] = field(default=(), repr=False)


def workflow_event(
    ctx: TenantContext,
    key: UUID,
    kind: str,
    run: WorkflowRun | None = None,
    step: Step | None = None,
) -> EventDraft:
    payload: JsonObject = {"user_id": str(ctx.user_id), "workflow_id": str(key)}
    if run:
        payload.update(workflow_run_id=str(run.id), status=run.status)
    if step:
        payload.update(node_id=step.node_id, attempt=step.attempt, status=step.status)
    return EventDraft(
        Owner.user(ctx.user_id), EventActor("system", None, "internal"), kind, payload
    )


def wake(ctx: TenantContext, run: WorkflowRun) -> JobDraft:
    assert run.wake_at
    return JobDraft(
        "interactive",
        WAKE,
        run.wake_at,
        f"{WAKE}:{run.id}:{run.revision}",
        ctx.user_id,
        {"run_id": str(run.id), "revision": str(run.revision)},
    )


class WorkflowStore(Protocol):
    def unit(
        self, ctx: TenantContext, work: UnitOfWork | None = None
    ) -> AbstractAsyncContextManager[UnitOfWork]:
        """Reuse the idempotency transaction or start an owner transaction."""

    async def define(self, ctx: TenantContext, item: Workflow, work: UnitOfWork) -> None:
        """Create a definition, or update its previous version under a lock."""

    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Workflow | None:
        """Exclude deleted definitions. Lock the selected row when work is provided."""

    async def definitions(
        self, ctx: TenantContext, after: UUID | None = None, limit: int = 100
    ) -> list[Workflow]:
        """Page through non-deleted definitions by ID."""

    async def run(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> WorkflowRun | None:
        """Load the pinned graph and step ledger. Lock mutations by run."""

    async def persist(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        changed: list[Step],
        now: datetime,
        work: UnitOfWork,
    ) -> None:
        """Advance exactly one revision with its step changes, events and next wake."""

    async def active(self, ctx: TenantContext, work: UnitOfWork) -> bool:
        """Lock the active account before issuing work."""

    async def read(self, ctx: TenantContext, key: UUID, name: str, work: UnitOfWork) -> JsonValue:
        """Read one field of a personally owned record."""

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
        """Create a single-use workflow approval and queue expiry."""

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
        """Read, expire or cancel only the approval associated with this run."""

    async def input_for(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        """Read the immutable task input for the supervisor."""

    async def notice(self, ctx: TenantContext, key: UUID) -> str | None:
        """Hydrate an inbox notice from its completed step ID."""
