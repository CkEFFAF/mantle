"""Tasks, runs and steering messages with the task state machine (m22 §2, §4.1)."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, TrustLevel, origin

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork
from .wake_protocol import WakeFacts, WakePacket

type TaskStatus = Literal["queued", "running", "waiting", "paused", "done", "failed", "cancelled"]
type RunStatus = Literal["running", "waiting", "paused", "done", "failed", "cancelled", "lost"]
type WaitingOn = Literal["user", "approval", "device", "quota", "schedule", "dependency"]
type SteeringKind = Literal["steer", "interrupt"]
TERMINAL: frozenset[str] = frozenset({"done", "failed", "cancelled"})
DEVICE_RECHECK = "device.recheck"
ACTIVE_RUN: frozenset[str] = frozenset({"running", "waiting"})
RUN_LEASE_SECONDS = 30
# Which task states each state may move to. ``queued → running`` only happens through
# ``start_next``; ``running → queued`` is a lost run going back to the queue.
TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"paused", "cancelled"}),
    "running": frozenset({"waiting", "paused", "done", "failed", "cancelled", "queued"}),
    "waiting": frozenset({"running", "paused", "failed", "cancelled"}),
    "paused": frozenset({"queued", "cancelled"}),
    "done": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}


_RUN_FOR: dict[str, RunStatus] = {
    "running": "running",
    "waiting": "waiting",
    "paused": "paused",
    "done": "done",
    "failed": "failed",
    "cancelled": "cancelled",
}


def run_status_after(task_status: str, *, lost: bool = False) -> RunStatus | None:
    """What the task's active run becomes when the task moves to ``task_status``."""
    if task_status == "queued":
        return "lost" if lost else None
    return _RUN_FOR.get(task_status)


class TaskNotFound(LookupError):
    pass


class RunNotFound(LookupError):
    pass


class TaskConflict(ValueError):
    """A stale version or a transition the state machine does not allow."""

    def __init__(self, current: int | None = None, *, reason: str = "version") -> None:
        super().__init__("Task conflict")
        self.current = current
        self.reason = reason


class InvalidTask(ValueError):
    pass


HANDOFF_SOURCE = "bot_handoff"
HANDOFF_REPLY_SOURCE = "bot_handoff_reply"
REPLY_ID = "reply_task_id"
"""``created_by`` key of a handoff: the id of the task that will bring the result back."""
TEAM = "team"
"""``created_by`` key: the bots asked to do one thing together, the lead first (0022)."""
TEAM_STOPPED = "team_stopped"
"""``created_by`` key of a team's first task: the user stopped the whole team."""
CONTINUES = "continues"
"""``created_by`` key: the finished task a new one follows up, or null for a new topic."""
MACHINE_PROMPTS = (
    "research.reminder",
    "research.run.report",
    "device.background",
    "research.automation",
)
"""Task sources whose chat message the system wrote in the user's name (0016 §2)."""
HANDOFF_FINISHED = "handoff.finished"
"""Job: wake the bot that handed work over (0015 §4)."""


def machine_prompt(created_by: Mapping[str, JsonValue], message_id: UUID) -> bool:
    """Whether the system wrote this message in the user's name to start the task."""
    return created_by.get("source") in MACHINE_PROMPTS and created_by.get("message_id") == str(
        message_id
    )


@dataclass(frozen=True, slots=True)
class Task:
    id: UUID
    bot_id: UUID
    scope_id: str | None
    conversation_id: UUID | None
    title: str
    description: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    waiting_reason: str | None
    progress: JsonObject
    priority: int
    parent_id: UUID | None
    created_by: JsonObject
    version: int
    created_at: datetime
    updated_at: datetime
    has_device_job: bool = False
    trigger_id: UUID | None = None
    workflow_run_id: UUID | None = None
    background: bool = False
    """Commands it left running will wake its bot to go on (0011 §4.6)."""

    @property
    def untrusted_handoff(self) -> bool:
        """Copied and automated requests can carry untrusted external text."""
        return (
            self.created_by.get("source")
            in ("handoff", "trigger", "workflow", HANDOFF_SOURCE, HANDOFF_REPLY_SOURCE)
            and self.created_by.get("trust") == "untrusted"
        )

    def request_trust(self, user_id: UUID) -> TrustLevel:
        """How far the request text itself is trusted, before any message is read."""
        if self.untrusted_handoff:
            return "untrusted"
        if self.created_by.get("id") == str(user_id):
            return "trusted"
        if (
            self.created_by.get("source") in (HANDOFF_SOURCE, HANDOFF_REPLY_SOURCE)
            and self.created_by.get("trust") == "internal"
        ):
            # Written by the user's own bot from material that carried no outside text.
            return "internal"
        return "untrusted"


@dataclass(frozen=True, slots=True)
class Run:
    id: UUID
    task_id: UUID
    bot_id: UUID
    attempt: int
    status: RunStatus
    lease_epoch: int
    checkpoint: JsonObject
    summary: str | None
    error_code: str | None
    started_at: datetime
    ended_at: datetime | None
    lease_expires_at: datetime | None = None
    tainted_by: tuple[RefId, ...] = ()
    device_id: UUID | None = None


def resume_marker(task: Task, status: RunStatus) -> JsonObject:
    if status == "running" and task.status == "waiting":
        return {"_wake_pending": {"reason": task.waiting_on, "since": task.updated_at.isoformat()}}
    return {}


def wake_since(run: Run, fallback: datetime) -> datetime:
    pending = run.checkpoint.get("_wake_pending")
    if isinstance(pending, dict) and isinstance(start := pending.get("since"), str):
        return datetime.fromisoformat(start)
    return fallback


def wake_checkpoint(run: Run, packet: WakePacket) -> JsonObject | None:
    if packet.task_id != run.task_id:
        raise RunNotFound
    saved = dict(run.checkpoint)
    original = saved.get("wake")
    if (
        isinstance(original, dict)
        and original.get("lease_epoch") == run.lease_epoch
        and "_wake_pending" not in saved
    ):
        return None
    saved.pop("_wake_pending", None)
    saved["wake"] = packet.checkpoint(run.lease_epoch)
    return saved


def keep_wake(run: Run, checkpoint: JsonObject) -> JsonObject:
    # Only the transition and fenced wake writer may set these keys.
    saved = dict(checkpoint)
    for key in ("wake", "_wake_pending"):
        saved.pop(key, None)
        if key in run.checkpoint:
            saved[key] = run.checkpoint[key]
    return saved


PENDING_ACTION = (
    "approval_id",
    "native_pending",
    "connector_pending",
    "acp_connector",
    "acp_standing",
    "acp_delivery",
    "mcp_pending",
)
"""What a run keeps while an action waits for approval."""


def next_attempt_checkpoint(previous: JsonObject) -> JsonObject:
    """Keep completed work but never transfer approval authority across attempts."""
    dropped = (*PENDING_ACTION, "mcp_completed", "wake", "_wake_pending")
    return {key: value for key, value in previous.items() if key not in dropped}


def owns_run_lease(
    current: Run | None, lease: Run, now: datetime, *, expired: bool = False
) -> bool:
    if (
        current is None
        or current.id != lease.id
        or current.lease_epoch != lease.lease_epoch
        or current.device_id != lease.device_id
        or current.status != "running"
    ):
        return False
    if expired:
        return current.lease_expires_at is not None and current.lease_expires_at <= now
    if lease.lease_expires_at is None:
        return current.lease_expires_at is None
    return current.lease_expires_at is not None and current.lease_expires_at > now


@dataclass(frozen=True, slots=True)
class TaskDraft:
    id: UUID
    bot_id: UUID
    title: str
    created_by: JsonObject
    description: str = ""
    scope_id: str | None = None
    conversation_id: UUID | None = None
    priority: int = 0
    parent_id: UUID | None = None
    device_job: JsonObject | None = field(default=None, repr=False)
    trigger_id: UUID | None = None
    workflow_run_id: UUID | None = None

    def __post_init__(self) -> None:
        if not 1 <= len(self.title) <= 200 or not -100 <= self.priority <= 100:
            raise InvalidTask("Invalid task")


@dataclass(frozen=True, slots=True)
class TaskChanges:
    title: str | None = None
    description: str | None = None
    priority: int | None = None
    progress: JsonObject | None = None


@dataclass(frozen=True, slots=True)
class Transition:
    to: TaskStatus
    waiting_on: WaitingOn | None = None
    reason: str | None = None
    summary: str | None = None
    error_code: str | None = None
    lost: bool = False
    set_aside: bool = False
    """Go on without the action that waited for approval: the user said something first."""
    note: JsonObject = field(default_factory=dict)
    """Written into the run's checkpoint in the same step, so a late caller cannot undo it."""

    def __post_init__(self) -> None:
        if (self.to == "waiting") != (self.waiting_on is not None) or (
            self.waiting_on is not None and not self.reason
        ):
            raise InvalidTask("Waiting needs a reason and what it waits on")


@dataclass(frozen=True, slots=True)
class TaskFilter:
    bot_id: UUID | None = None
    status: TaskStatus | None = None
    scope_id: str | None = None
    conversation_id: UUID | None = None
    active_only: bool = False
    cursor: tuple[datetime, UUID] | None = None
    waiting_on: WaitingOn | None = None


@dataclass(frozen=True, slots=True)
class Steering:
    id: UUID
    run_id: UUID
    message_id: UUID | None
    kind: SteeringKind
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChatWork:
    """One unfinished task of a chat, and the user's messages its bot has not read yet."""

    task: Task
    run_id: UUID | None
    unread: tuple[UUID, ...] = ()
    started_at: datetime | None = None
    """Moved on by the time the run waited, so that the time since then is the time it worked."""
    resumed_at: datetime | None = None
    """When it last went on after waiting; ``None`` if it never waited."""


def task_event(ctx: TenantContext, task: Task, event_type: str) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {
            "user_id": str(ctx.user_id),
            "task_id": str(task.id),
            "bot_id": str(task.bot_id),
            "status": task.status,
        },
        request_id=UUID(request_id) if request_id else None,
    )


def run_event(ctx: TenantContext, run: Run, event_type: str) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("system", None, "internal"),
        event_type,
        {
            "user_id": str(ctx.user_id),
            "task_id": str(run.task_id),
            "bot_id": str(run.bot_id),
            "run_id": str(run.id),
            "status": run.status,
        },
        request_id=UUID(request_id) if request_id else None,
        provenance=origin("system", f"run:{run.id}", bot_id=run.bot_id),
    )


class TaskStore(Protocol):
    async def create(
        self, ctx: TenantContext, draft: TaskDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Task:
        """Queue a task for one of the caller's bots; an unknown bot raises ``TaskNotFound``."""
        ...

    async def get(
        self,
        ctx: TenantContext,
        task_id: UUID,
        *,
        work: UnitOfWork | None = None,
        lock: bool = False,
    ) -> Task | None: ...

    async def device_job(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None: ...

    async def list_tasks(
        self, ctx: TenantContext, filters: TaskFilter, *, limit: int = 50
    ) -> list[Task]:
        """Newest first."""
        ...

    async def update(
        self,
        ctx: TenantContext,
        task_id: UUID,
        changes: TaskChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Task: ...

    async def transition(
        self,
        ctx: TenantContext,
        task_id: UUID,
        change: Transition,
        expected_version: int | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        lease: Run | None = None,
    ) -> Task:
        """Move the task and its active run; disallowed moves raise ``TaskConflict``."""
        ...

    async def stop_team(self, ctx: TenantContext, root_id: UUID, now: datetime) -> Task:
        """Mark a team's first task so that nobody is woken to merge; else ``TaskNotFound``."""
        ...

    async def start_next(
        self, ctx: TenantContext, bot_id: UUID, run_id: UUID, now: datetime, *, user_limit: int
    ) -> Run | None:
        """Start the bot's best queued task if the bot and the user have a free slot."""
        ...

    async def wake_facts(self, ctx: TenantContext, lease: Run, now: datetime) -> WakeFacts: ...

    async def save_wake(
        self, ctx: TenantContext, lease: Run, packet: WakePacket, now: datetime, *, work: UnitOfWork
    ) -> bool:
        """Write only once per leased activation. Return true for the first writer."""
        ...

    async def checkpoint(
        self,
        ctx: TenantContext,
        run_id: UUID,
        checkpoint: JsonObject,
        progress: JsonObject | None,
        *,
        fence: tuple[Run, datetime] | None = None,
        tainted_by: Collection[RefId] = (),
    ) -> None:
        """Save an active run's checkpoint (and the task's progress); else ``RunNotFound``."""
        ...

    async def runs(
        self, ctx: TenantContext, task_id: UUID, *, work: UnitOfWork | None = None
    ) -> list[Run]: ...

    async def get_run(self, ctx: TenantContext, run_id: UUID) -> Run | None: ...

    async def claim_run(
        self,
        ctx: TenantContext,
        run_id: UUID,
        now: datetime,
        *,
        epoch: int | None = None,
        device_id: UUID | None = None,
    ) -> Run | None: ...

    async def renew_run(self, ctx: TenantContext, run: Run, now: datetime) -> bool: ...

    async def check_lease(
        self, ctx: TenantContext, lease: Run, now: datetime, *, work: UnitOfWork
    ) -> bool: ...

    async def steer(
        self,
        ctx: TenantContext,
        steering_id: UUID,
        run_id: UUID,
        kind: SteeringKind,
        message_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Steering:
        """Queue a steer or an interrupt for an active run; else ``RunNotFound``."""
        ...

    async def take_steering(
        self, ctx: TenantContext, run_id: UUID, now: datetime, *, lease: Run | None = None
    ) -> list[Steering]:
        """Undelivered steering for the run, oldest first, marked delivered."""
        ...

    async def owner_waits(self, ctx: TenantContext, run_id: UUID) -> bool:
        """Whether the owner said something, or asked to stop, that the run has not taken yet.
        Another person's message in a shared chat waits for a safe point."""
        ...

    async def work_in(self, ctx: TenantContext, conversation_id: UUID) -> list[ChatWork]:
        """The queued, running and waiting tasks of one chat, oldest first."""
        ...
