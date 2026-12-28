"""Commands a bot left running on a device, and what became of them (0011 §4.6)."""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type BackgroundStatus = Literal["running", "done", "failed", "stopped", "lost"]
type StoppedBy = Literal["user", "bot", "rule"]
type Way = Literal["up", "flat", "down"]
BACKGROUND_SOURCE = "device.background"
"""``created_by`` source of the task that goes on once the commands are over."""
MAX_LABEL = 120
MAX_TAIL = 4000
RECENT = 20


class BackgroundMissing(LookupError):
    """No such command, device or task of this owner."""


@dataclass(frozen=True, slots=True)
class BackgroundCommand:
    id: UUID
    device_id: UUID
    bot_id: UUID
    task_id: UUID
    conversation_id: UUID | None
    scope_id: str | None
    label: str
    command: str = field(repr=False)
    cwd: str = field(repr=False)
    started_at: datetime
    admin: bool = False
    expected_s: int | None = None
    status: BackgroundStatus = "running"
    exit_code: int | None = None
    stopped_by: StoppedBy | None = None
    log_tail: str | None = field(default=None, repr=False)
    ended_at: datetime | None = None
    checked_at: datetime | None = None
    """When the bot was asked to look because this took much longer than it said."""
    told_at: datetime | None = None
    """When the bot heard, or nobody was left to tell."""
    wake_task_id: UUID | None = None
    variant_id: UUID | None = None
    """The experiment record this belongs to (0023)."""
    run_id: UUID | None = None
    log_path: str | None = None
    """Where the command writes, when that is not its own output."""
    epoch: int | None = None
    epochs: int | None = None
    epoch_at: datetime | None = None
    """When ``epoch`` was first seen."""
    first_epoch: int | None = None
    first_epoch_at: datetime | None = None
    gpus: tuple[int, ...] = ()
    """The GPUs it works on: named by the command at first, then as the device sees them."""
    gpu_name: str | None = None
    records_open: bool = False
    """Its script may write records with the SDK, and not all of them were read yet (0023 §5)."""
    records_at: int = 0
    """How far they were read, in bytes."""
    points: int = 0
    """How many numbers they held."""
    goal: JsonObject | None = None
    """What the script calls its goal, for the summary at the end."""
    alerts: int = 0
    """How many of its alerts were put into the chat."""
    asks: tuple[str, ...] = field(default=(), repr=False)
    """What the script last asked its bot to judge. Outside text."""
    ask_at: datetime | None = None
    asked_at: datetime | None = None
    """When the bot was last woken for that."""

    analysing: bool = False
    """It was stopped to be looked at, not to be left alone (0024 §3)."""
    stop_rule_id: UUID | None = None
    trend: Way | None = None
    """Where the main validation metric is going (0024 §4). ``None`` before there is a curve."""
    trend_metric: str | None = None
    best_step: int | None = None
    best_value: float | None = None
    after_best: int | None = None
    """Evaluations since the best one."""
    auto_stop: bool = True
    """``False``: started before Mantle stopped anything by itself."""

    @property
    def asking(self) -> bool:
        """The script asked for judgement and its bot has not been told."""
        return self.ask_at is not None and (self.asked_at is None or self.asked_at < self.ask_at)

    @property
    def due_at(self) -> datetime | None:
        """From the pace of the epochs once two were seen, else what the bot expected."""
        if (
            self.epoch is not None
            and self.epochs is not None
            and self.epoch_at is not None
            and self.first_epoch is not None
            and self.first_epoch_at is not None
            and self.first_epoch < self.epoch <= self.epochs
        ):
            pace = (self.epoch_at - self.first_epoch_at) / (self.epoch - self.first_epoch)
            return self.epoch_at + pace * (self.epochs - self.epoch + 1)
        return None if self.expected_s is None else self.started_at + self.expected

    @property
    def expected(self) -> timedelta:
        return timedelta(seconds=self.expected_s or 0)

    def overdue(self, now: datetime) -> bool:
        """Far beyond what the bot expected, and it has not been asked to look yet."""
        if self.status != "running" or self.expected_s is None or self.checked_at is not None:
            return False
        late = max(2 * self.expected, self.expected + timedelta(minutes=15))
        return now - self.started_at > late


@dataclass(frozen=True, slots=True)
class Tracking:
    """What a command turned out to train. ``None`` leaves a field as it is."""

    variant_id: UUID | None = None
    run_id: UUID | None = None
    log_path: str | None = None
    epochs: int | None = None


MAX_ASKS = 5


@dataclass(frozen=True, slots=True)
class Read:
    """What one look at the records of a command found."""

    start: int
    """Where it began. Another reader that got there first makes this one count for nothing."""
    end: int
    points: int = 0
    goal: JsonObject | None = None
    alerts: int = 0
    asks: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class Course:
    """What one look at the validation curve of a running command found."""

    way: Way
    metric: str
    best_step: int
    best_value: float
    after_best: int


@dataclass(frozen=True, slots=True)
class Ending:
    status: BackgroundStatus
    exit_code: int | None = None
    log_tail: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.status == "running":
            raise ValueError("A command that runs has not ended")


class BackgroundStore(Protocol):
    async def start(self, ctx: TenantContext, command: BackgroundCommand) -> None:
        """Written before the device is asked. Raises ``BackgroundMissing``."""
        ...

    async def abandon(self, ctx: TenantContext, command_id: UUID) -> None:
        """The device did not start it."""
        ...

    async def get(self, ctx: TenantContext, command_id: UUID) -> BackgroundCommand | None: ...

    async def of_bot(self, ctx: TenantContext, bot_id: UUID) -> list[BackgroundCommand]:
        """What runs, then the latest ``RECENT`` that ended."""
        ...

    async def of_chat(self, ctx: TenantContext, conversation_id: UUID) -> list[BackgroundCommand]:
        """What runs or has not been told yet, oldest first."""
        ...

    async def of_project(self, ctx: TenantContext, scope_id: str) -> list[BackgroundCommand]:
        """What runs, then the latest ``RECENT`` that ended."""
        ...

    async def ask(self, ctx: TenantContext, command_id: UUID, text: str, now: datetime) -> bool:
        """Have its bot woken to judge something while it runs."""
        ...

    async def open(self, ctx: TenantContext) -> list[BackgroundCommand]:
        """What runs, and undelivered ends not held for a user reply. Oldest first."""
        ...

    async def stopping(
        self,
        ctx: TenantContext,
        command_id: UUID,
        by: StoppedBy,
        *,
        analyse: bool = False,
        rule_id: UUID | None = None,
    ) -> None:
        """Remember who asked first, if it still runs, and whether anyone wants it analysed.
        The end itself comes from the device."""
        ...

    async def course(
        self, ctx: TenantContext, command_id: UUID, course: Course, now: datetime, *, ask: bool
    ) -> bool:
        """Note where a running command is going; ``False`` when nothing changed. With ``ask``
        its bot is woken once for each turn away from getting better."""
        ...

    async def finish(
        self, ctx: TenantContext, command_id: UUID, ending: Ending, now: datetime
    ) -> BackgroundCommand | None:
        """The first report counts; ``None`` for a repeated or unknown one. The experiment it
        belongs to ends with it."""
        ...

    async def track(
        self, ctx: TenantContext, command_id: UUID, tracking: Tracking
    ) -> BackgroundCommand | None: ...

    async def reached(
        self, ctx: TenantContext, command_id: UUID, epoch: int, epochs: int | None, now: datetime
    ) -> bool:
        """Note the epoch a running command is in. ``False`` when it was known or lies behind."""
        ...

    async def recording(self, ctx: TenantContext) -> list[BackgroundCommand]:
        """Commands whose records are not all read, also when they are over. Oldest first."""
        ...

    async def record(
        self, ctx: TenantContext, command_id: UUID, read: Read, now: datetime
    ) -> BackgroundCommand | None:
        """Note what was read. ``None`` when it was read already."""
        ...

    async def recorded(self, ctx: TenantContext, command_id: UUID) -> bool:
        """Nothing more will come. ``False`` when that was known."""
        ...

    async def asked(
        self, ctx: TenantContext, command_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        """Claim the wake-up for what the script asked. ``False`` when somebody did."""
        ...

    async def uses(
        self, ctx: TenantContext, command_id: UUID, gpus: tuple[int, ...], name: str | None
    ) -> bool:
        """Note the GPUs a running command works on, in its run too. ``False`` if known."""
        ...

    async def tell(
        self,
        ctx: TenantContext,
        ids: Collection[UUID],
        now: datetime,
        *,
        wake: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> list[UUID]:
        """Claim ended commands for one wake-up. Returns those nobody had claimed."""
        ...

    async def checked(
        self, ctx: TenantContext, command_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        """Claim the one reminder that this takes too long."""
        ...

    async def wakes(
        self, ctx: TenantContext, bot_id: UUID, since: datetime, *, work: UnitOfWork | None = None
    ) -> int:
        """Count distinct tasks started by commands. With work, serialize starts for this bot."""
        ...
