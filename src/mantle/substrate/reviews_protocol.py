"""Review councils: several bots look at one piece of content, the owner picks (0018)."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .duties_protocol import OPINION, DutyStatus, DutyTask
from .protocol import UnitOfWork

type SubjectKind = Literal[
    "research_draft", "learning_section", "learning_visual", "learning_question"
]
type CouncilStatus = Literal["planning", "ready", "reviewing", "done", "stopped", "adopted"]

REVIEW_PLAN = "review.plan"
"""Job: propose the viewpoints for one council."""
REVIEW_RUN = "review.run"
"""Job: one seat reads the content."""
REVIEW_DONE = "review.done"
MAX_SEATS = 8
MAX_LENSES = 50
MAX_CONTENT = 200_000
OPEN: frozenset[CouncilStatus] = frozenset(("planning", "ready", "reviewing"))
ENDED: frozenset[DutyStatus] = frozenset(("done", "failed", "cancelled"))


class ReviewNotFound(LookupError):
    pass


class ReviewConflict(ValueError):
    """The council has moved on, or this content already has one that is open."""


class InvalidReview(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Council:
    id: UUID
    scope_id: str
    kind: SubjectKind
    subject_id: UUID
    subject_version: int
    title: str
    content: str = field(repr=False)
    """What the bots read. Kept, so an opinion always points into the text it was about."""
    purpose: str = field(repr=False)
    author_bot_id: UUID | None
    created_at: datetime
    updated_at: datetime
    note: str = ""
    status: CouncilStatus = "planning"
    plan_failed: bool = False
    adopted: JsonObject | None = field(default=None, repr=False)
    version: int = 1
    previous_id: UUID | None = None
    """The council whose adopted opinions led to this version: only what changed is read."""
    redo_id: UUID | None = None
    """The task that got the adopted opinions."""
    redone_id: UUID | None = None
    """The content that came back."""
    redo_failed: bool = False

    def __post_init__(self) -> None:
        if (
            not 1 <= len(self.title) <= 300
            or not 1 <= len(self.content) <= MAX_CONTENT
            or len(self.purpose) > 4000
            or len(self.note) > 1000
            or "\x00" in self.title + self.content + self.purpose + self.note
        ):
            raise InvalidReview("council")


@dataclass(frozen=True, slots=True)
class Seat:
    """One viewpoint and the bot that takes it. What it said is the output of its task."""

    id: UUID
    lens: str
    looks_at: str
    why: str
    bot_id: UUID
    task_id: UUID | None = None
    status: DutyStatus | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    output: JsonObject | None = field(default=None, repr=False)
    executor: JsonObject | None = None

    def __post_init__(self) -> None:
        if (
            not 1 <= len(self.lens) <= 40
            or not 1 <= len(self.looks_at) <= 400
            or len(self.why) > 400
            or "\x00" in self.lens + self.looks_at + self.why
        ):
            raise InvalidReview("seat")


@dataclass(frozen=True, slots=True)
class Lens:
    """A viewpoint the owner kept for later."""

    id: UUID
    lens: str
    looks_at: str
    created_at: datetime

    def __post_init__(self) -> None:
        if (
            not 1 <= len(self.lens) <= 40
            or not 1 <= len(self.looks_at) <= 400
            or "\x00" in self.lens + self.looks_at
        ):
            raise InvalidReview("lens")


@dataclass(frozen=True, slots=True)
class Session:
    council: Council
    seats: tuple[Seat, ...] = ()


def moved(
    council: Council,
    version: int,
    allowed: frozenset[CouncilStatus],
    status: CouncilStatus,
    now: datetime,
) -> Council:
    if council.version != version or council.status not in allowed:
        raise ReviewConflict
    return replace(council, status=status, version=version + 1, updated_at=now)


def pending(seats: Sequence[Seat]) -> bool:
    """Whether a seat is still to answer. One whose task was removed never will."""
    return any(seat.status is not None and seat.status not in ENDED for seat in seats)


def check_seats(seats: Sequence[Seat], tasks: Sequence[DutyTask]) -> None:
    if (
        not 1 <= len(seats) <= MAX_SEATS
        or len({seat.id for seat in seats}) != len(seats)
        or [(seat.task_id, seat.bot_id) for seat in seats] != [(t.id, t.bot_id) for t in tasks]
        or any(task.duty != OPINION for task in tasks)
    ):
        raise InvalidReview("seats")


class ReviewStore(Protocol):
    async def open(self, ctx: TenantContext, council: Council, seats: Sequence[Seat] = ()) -> None:
        """Queues the proposal of viewpoints, unless it is ``ready`` and brings its seats.
        ``ReviewConflict``: one is already open."""
        ...

    async def get(self, ctx: TenantContext, council_id: UUID) -> Session: ...

    async def latest(
        self, ctx: TenantContext, kind: SubjectKind, subject_id: UUID
    ) -> Session | None: ...

    async def answered(
        self, ctx: TenantContext, kind: SubjectKind, subject_id: UUID
    ) -> Session | None:
        """The latest council whose adopted opinions this content is the answer to."""
        ...

    async def planned(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        seats: Sequence[Seat],
        now: datetime,
    ) -> None:
        """No seats: nothing could be proposed and the owner writes their own."""
        ...

    async def replan(
        self, ctx: TenantContext, council_id: UUID, version: int, note: str, now: datetime
    ) -> Session: ...

    async def start(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        note: str,
        seats: Sequence[Seat],
        tasks: Sequence[DutyTask],
        now: datetime,
    ) -> Session:
        """The owner's seats replace the proposed ones and every one of them gets its task."""
        ...

    async def retry(
        self, ctx: TenantContext, council_id: UUID, seat_id: UUID, task: DutyTask, now: datetime
    ) -> Session:
        """Only a seat that failed. The other opinions stay."""
        ...

    async def settle(
        self, ctx: TenantContext, task_id: UUID, now: datetime, *, give_up: bool = False
    ) -> bool:
        """After a seat's task ended: the last one finishes the council (True) and sends a notice.
        ``give_up`` fails a task whose worker is gone; reading has no effect worth protecting."""
        ...

    async def stop(
        self, ctx: TenantContext, council_id: UUID, version: int, now: datetime
    ) -> Session: ...

    async def adopt(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        adopted: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Session:
        """Seats that are still reading are stopped."""
        ...

    async def handed(
        self,
        ctx: TenantContext,
        council_id: UUID,
        task_id: UUID,
        *,
        after: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> None:
        """Who makes the change. ``after``: the failed task this one takes over from."""
        ...

    async def history(self, ctx: TenantContext, kind: SubjectKind) -> list[JsonObject]:
        """What the owner adopted from the latest twenty councils on this kind of content."""
        ...

    async def lenses(self, ctx: TenantContext) -> list[Lens]: ...

    async def keep(self, ctx: TenantContext, lens: Lens) -> None:
        """A lens with the same name is replaced."""
        ...

    async def forget(self, ctx: TenantContext, lens_id: UUID) -> None: ...
