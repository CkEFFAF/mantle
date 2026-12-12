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


@dataclass(frozen=True, slots=True)
class Night:
    owner: UUID
    day: date

    def check(self, ctx: TenantContext) -> None:
        if self.owner != ctx.user_id:
            raise ValueError("Nightly owner mismatch")

    def jobs(self, when: datetime) -> tuple[JobDraft, ...]:
        day = self.day.isoformat()
        return tuple(
            JobDraft(
                "background", kind, when, f"{kind}:{self.owner}:{day}", self.owner, {"day": day}
            )
            for kind in (NIGHTLY, EXPIRE_QUESTIONS)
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
