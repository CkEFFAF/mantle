"""How much of research goes on without the owner (0026).

``high``: a run that ended wakes a bot to complete its record, what bots write into records and
saved documents counts at once, and another bot checks the day at night. What to run next and what
counts as a finding stay with the owner at every level.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type Level = Literal["standard", "high"]
type WorkKind = Literal["analysis", "review", "look", "weekly"]
type WorkOutcome = Literal["sent", "empty", "limited"]
AUTOMATION_SOURCE = "research.automation"
"""``created_by`` source of the tasks this level starts."""
LOOK_AT = "_look_at"
"""Where a run keeps the epochs its script or its bot named, in the summary."""
LOOK_ENV = "MANTLE_LOOK_AT"
"""The same for an item of the queue, as ``40,55,70``."""
MAX_RUNS = 30
MAX_CHANGES = 60
MAX_LOOKS = 12
RECORD_FIELDS = frozenset({"title", "change_summary", "result_summary", "analysis"})
"""What completes a record. ``decision`` and ``status`` say what follows, so the owner decides."""
WRITES_COUNT = (
    "本项目是高度自动化：你用 research.variant.update 写的 result_summary、analysis 直接写进记录，"
    "用 research.doc.draft 带 updates 改的文档直接成为新版本，不用等用户点采纳；decision 和 status 不能和它们写在同一次提交里。"
)
OWNER_DECIDES = (
    "排新实验、新想法和新变体、登记或修改发现、登记基线、变体的去留，都由用户和你在对话里定："
    "有建议就写在回复里，不要自己动手。"
)


class AutomationConflict(ValueError):
    pass


class InvalidAutomation(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class Automation:
    level: Level = "standard"
    analyst_id: UUID | None = None
    """Woken for a run nobody waits for. ``None``: the bot that diagnoses, or one of the project."""
    reviewer_id: UUID | None = None
    """Checks the day. ``None``: the project's Claude bot."""
    review_at: int = 0
    """Minutes after midnight in ``zone``."""
    zone: str | None = None
    """``None``: the time zone of the account."""
    look_at: tuple[int, ...] = ()
    """Epochs at which a training asks its bot whether going on is worth the GPU, whatever the
    level. A script or an experiment that names its own epochs comes first."""
    since: datetime | None = None
    """When the level was last changed. What ended before is left alone."""
    weekly_day: int | None = 1
    """The day several bots write the weekly report (0027), Monday is 0. ``None``: never."""
    weekly_at: int = 1020
    """Minutes after midnight in ``zone``."""
    version: int = 0

    @property
    def high(self) -> bool:
        return self.level == "high"


@dataclass(frozen=True, slots=True)
class EndedRun:
    id: UUID
    variant_id: UUID
    ref: str
    end_reason: str
    ended_at: datetime


@dataclass(frozen=True, slots=True)
class AutoChange:
    """What a bot wrote that counted without the owner."""

    bot_id: UUID
    tool: str
    target: str
    """The ref to read it by: ``idea/variant`` or ``D-01``."""
    fields: tuple[str, ...]
    at: datetime


@dataclass(frozen=True, slots=True)
class Work:
    scope_id: str
    kind: WorkKind
    key: str
    outcome: WorkOutcome
    task_id: UUID | None
    at: datetime


def adoptable(tool: str, proposal: JsonObject) -> bool:
    """Whether a suggestion counts at once at the high level."""
    if tool == "research.variant.update":
        changed = set(proposal) - {"variant_id", "version"}
        return bool(changed) and changed <= RECORD_FIELDS
    # Whether a training is worth its GPU is what the bot was woken to judge.
    return (
        tool == "research.doc.draft"
        and bool(proposal.get("updates"))
        or tool == "research.run.stop"
    )


def looks_of(said: object, env: object, default: tuple[int, ...]) -> tuple[int, ...]:
    """The epochs that count for one training: its own, those of its queue item, the owner's."""
    if isinstance(said, list):
        return tuple(sorted({n for n in said if type(n) is int and n > 0}))[:MAX_LOOKS]
    if isinstance(env, str):
        found = {int(n) for n in env.split(",") if n.strip().isdecimal() and len(n.strip()) <= 7}
        return tuple(sorted(found - {0}))[:MAX_LOOKS]
    return default


def check_automation(said: Automation) -> None:
    if said.level not in ("standard", "high"):
        raise InvalidAutomation("level")
    if type(said.review_at) is not int or not 0 <= said.review_at < 1440:
        raise InvalidAutomation("review_at")
    if type(said.weekly_at) is not int or not 0 <= said.weekly_at < 1440:
        raise InvalidAutomation("weekly_at")
    if said.weekly_day is not None and (
        type(said.weekly_day) is not int or not 0 <= said.weekly_day < 7
    ):
        raise InvalidAutomation("weekly_day")
    if said.zone is not None:
        try:
            ZoneInfo(said.zone)
        except (ValueError, OSError, ZoneInfoNotFoundError):
            raise InvalidAutomation("zone") from None
    looks = said.look_at
    if (
        len(looks) > MAX_LOOKS
        or any(type(n) is not int or not 0 < n <= 1_000_000 for n in looks)
        or list(looks) != sorted(set(looks))
    ):
        raise InvalidAutomation("look_at")


class AutomationStore(Protocol):
    async def get(self, ctx: TenantContext) -> Automation: ...

    async def save(self, ctx: TenantContext, said: Automation, now: datetime) -> Automation:
        """``said.version`` is the one it replaces, 0 for the first. An unknown bot is invalid."""
        ...

    async def unattended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        """Runs that ended in ``[start, end)`` whose end wakes nobody and that were not handed on
        yet, oldest first. What the owner stopped or called invalid is left out."""
        ...

    async def ended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        """Every run of the project that ended in ``[start, end)``, oldest first."""
        ...

    async def changes(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime, but: UUID
    ) -> list[AutoChange]:
        """What bots other than ``but`` wrote by themselves in ``[start, end)``."""
        ...

    async def claim(
        self,
        ctx: TenantContext,
        scope_id: str,
        kind: WorkKind,
        keys: Collection[str],
        outcome: WorkOutcome,
        task_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> list[str]:
        """Note them as dealt with. Returns those nobody had noted before."""
        ...

    async def recent(
        self, ctx: TenantContext, *, kind: WorkKind | None = None, since: datetime
    ) -> list[Work]:
        """Newest first, at most 1000."""
        ...
