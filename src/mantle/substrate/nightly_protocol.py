"""Contract for one owner's resumable, local-calendar memory maintenance."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .jobs_protocol import JobDraft
from .memory_protocol import EMBED_MEMORY, MemoryItem

SCHEDULE = "memory.schedule"
NIGHTLY = "memory.nightly"
EXPIRE_QUESTIONS = "memory.expire_questions"
PAGE = 200
type Action = Literal["expire", "archive", "promote", "demote", "supersede", "purge"]
type Phase = Literal["items", "episodes", "done"]
type MaintenanceHour = Literal[3, 5] | None


@dataclass(frozen=True, slots=True)
class Night:
    owner: UUID
    day: date
    hour: MaintenanceHour = 3

    def check(self, ctx: TenantContext) -> None:
        if self.owner != ctx.user_id:
            raise ValueError("Nightly owner mismatch")

    def jobs(self, when: datetime) -> tuple[JobDraft, ...]:
        day = self.day.isoformat()
        choice = "off" if self.hour is None else str(self.hour)
        suffix = "" if self.hour == 3 else f":{choice}"
        payload = {"day": day} if self.hour == 3 else {"day": day, "maintenance_hour": choice}
        return (
            JobDraft(
                "background",
                NIGHTLY,
                when,
                f"{NIGHTLY}:{self.owner}:{day}{suffix}",
                self.owner,
                payload,
            ),
            JobDraft(
                "background",
                EXPIRE_QUESTIONS,
                when,
                f"{EXPIRE_QUESTIONS}:{self.owner}:{day}",
                self.owner,
                {"day": day},
            ),
        )

    def embed(self, object_id: UUID, episode: bool, now: datetime) -> JobDraft:
        field = "episode_id" if episode else "memory_id"
        return JobDraft(
            "background",
            EMBED_MEMORY,
            now,
            f"nightly.embed:{field}:{object_id}:{self.day.isoformat()}",
            self.owner,
            {field: str(object_id)},
            priority=-1,
        )


@dataclass(frozen=True, slots=True)
class Signals:
    recalled: int = 0
    used: int = 0
    demoted: bool = False
    episodes: int = 0
    successor: UUID | None = None
    pending_question: bool = False
    reverted: str | None = None
    decay_observation: bool = False
    machine_confirmed: bool = False
    """Marked as confirmed by the user on the strength of a message the system wrote."""


def observation_decay(item: MemoryItem, signals: Signals, now: datetime) -> bool:
    last = max(item.created_at, item.statement_at or item.created_at)
    return (
        signals.decay_observation
        and item.tier == "observed"
        and item.last_used_at is None
        and not signals.used
        and signals.episodes < 2
        and last <= now - timedelta(days=30)
    )


type Decide = Callable[[MemoryItem, Signals, datetime], Action | None]


def transition(item: MemoryItem, action: Action, signals: Signals, now: datetime) -> MemoryItem:
    item = replace(item, updated_at=now, version=item.version + 1)
    match action:
        case "archive":
            return replace(item, status="archived")
        case "expire":
            return replace(item, status="expired")
        case "promote":
            return replace(item, tier="observed")
        case "demote":
            if signals.machine_confirmed:
                return replace(item, tier="observed")
            if observation_decay(item, signals, now):
                return replace(item, tier="tentative")
            return replace(item, importance=item.importance / 2)
        case "supersede":
            return replace(item, status="superseded", superseded_by=signals.successor)
        case "purge":
            raise ValueError("Purging a tombstone has no successor")


def archive_episode(created: datetime, last_use: datetime | None, now: datetime) -> bool:
    return max(created, last_use or created) <= now - timedelta(days=365)


class NightSchedule(Protocol):
    async def due(
        self, hour: datetime, after: UUID | None, catch_up: bool
    ) -> list[tuple[Night, datetime]]: ...
    async def active(self, user: UUID) -> bool: ...


class NightStore(Protocol):
    async def step(
        self, ctx: TenantContext, night: Night, now: datetime, decide: Decide, model: str | None
    ) -> bool: ...
    async def expire_questions(self, ctx: TenantContext, night: Night, now: datetime) -> int: ...
