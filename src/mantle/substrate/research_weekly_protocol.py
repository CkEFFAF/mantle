"""The weekly report the bots write (0027): one issue for each project and week.

``data`` is what the server picked and measured, ``parts`` what the bots wrote about it. No bot
writes ``data``, so a number in a report is always one the training logged.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

PARTS = ("experiments", "figures", "findings", "paper", "summary")
"""``summary`` comes last: with it the issue is complete."""
MAX_ISSUES = 60
SETTLED = 0.4


class WeeklyNotFound(LookupError):
    pass


class InvalidWeekly(ValueError):
    """The message says what to change."""


@dataclass(frozen=True, slots=True)
class Issue:
    id: UUID
    scope_id: str
    period_start: datetime
    period_end: datetime
    data: JsonObject
    parts: JsonObject = field(default_factory=dict)
    task_id: UUID | None = None
    """The task of the bot that leads. ``None``: only the server's own draft."""
    started_at: datetime | None = None
    done_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WeekRun:
    """A run of the project that is no side job, with what its variant says about it."""

    run_id: UUID
    variant_id: UUID
    ref: str
    title: str
    idea: str
    change: str
    result: str
    status: str
    end_reason: str | None
    created_at: datetime
    ended_at: datetime | None
    parent_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class WeekFinding:
    id: UUID
    code: str
    kind: str
    title: str
    status: str
    variants: tuple[UUID, ...] = ()
    """What it rests on."""
    new: bool = True


@dataclass(frozen=True, slots=True)
class WeekDocument:
    id: UUID
    name: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class WeekMaterial:
    runs: tuple[WeekRun, ...] = ()
    """Every run of the project up to the end of the week, newest first."""
    findings: tuple[WeekFinding, ...] = ()
    documents: tuple[WeekDocument, ...] = ()
    running: int = 0
    queued: int = 0


@dataclass(frozen=True, slots=True)
class Value:
    key: str
    step: int
    value: float
    mean: float
    """Over the settled part of the run: one lucky evaluation is no result."""


class WeeklyStore(Protocol):
    async def timezone(self, ctx: TenantContext) -> str: ...

    async def issues(self, ctx: TenantContext, scope_id: str) -> list[Issue]:
        """Newest first, at most ``MAX_ISSUES``."""
        ...

    async def get(self, ctx: TenantContext, issue_id: UUID) -> Issue: ...

    async def save(
        self, ctx: TenantContext, issue: Issue, now: datetime, *, work: UnitOfWork | None = None
    ) -> Issue:
        """A new issue, or new ``data`` for the one of that week. Parts written stay; ``task_id``
        given: work on it starts again."""
        ...

    async def write(
        self,
        ctx: TenantContext,
        issue_id: UUID,
        part: str,
        content: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Issue: ...

    async def material(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> WeekMaterial: ...

    async def values(
        self,
        ctx: TenantContext,
        runs: Collection[UUID],
        primary: str,
        keys: Collection[str],
        *,
        lower: bool = False,
    ) -> dict[UUID, list[Value]]:
        """All metrics of a run at the one step where its primary metric was best, once the first
        ``SETTLED`` of the run is over."""
        ...
