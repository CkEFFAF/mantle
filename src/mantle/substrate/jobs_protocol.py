"""Queue records and lease-fenced operations for worker processes."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

type Lane = Literal["interactive", "background"]
type Identifiers = dict[str, str]

_KIND = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_ERROR = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True, slots=True)
class JobDraft:
    lane: Lane
    kind: str
    run_after: datetime
    idempotency_key: str
    owner_id: UUID | None = None
    payload: Identifiers = field(default_factory=dict, repr=False)
    priority: int = 0
    max_attempts: int = 10

    def __post_init__(self) -> None:
        if (
            self.lane not in ("interactive", "background")
            or not _KIND.fullmatch(self.kind)
            or not 1 <= len(self.idempotency_key) <= 200
            or not 1 <= self.max_attempts <= 32
            or not -(2**31) <= self.priority < 2**31
            or self.run_after.utcoffset() is None
            or len(self.payload) > 12
            or not all(
                _IDENTIFIER.fullmatch(key) and _IDENTIFIER.fullmatch(value)
                for key, value in self.payload.items()
            )
        ):
            raise ValueError("Invalid job")


@dataclass(frozen=True, slots=True)
class Job:
    id: int
    lane: Lane
    kind: str
    owner_id: UUID | None
    payload: Identifiers = field(repr=False)
    priority: int
    run_after: datetime
    attempts: int
    max_attempts: int
    idempotency_key: str = field(repr=False)
    locked_until: datetime | None
    last_error_code: str | None
    created_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True, slots=True)
class JobHealth:
    queued: int = 0
    running: int = 0
    dead_letters: int = 0


def validate_claim(lane: Lane, limit: int, lease_seconds: int) -> None:
    if (
        lane not in ("interactive", "background")
        or not 1 <= limit <= 100
        or not 1 <= lease_seconds <= 3600
    ):
        raise ValueError("Invalid job claim")


def validate_error(code: str) -> None:
    if not _ERROR.fullmatch(code):
        raise ValueError("Invalid job error code")


class JobQueue(Protocol):
    async def enqueue(self, draft: JobDraft, now: datetime) -> int: ...

    async def claim(
        self, lane: Lane, limit: int, lease_seconds: int, now: datetime
    ) -> list[Job]: ...

    async def complete(self, job: Job, now: datetime) -> bool: ...

    async def fail(self, job: Job, code: str, retry_at: datetime, now: datetime) -> bool: ...

    async def health(self, now: datetime) -> JobHealth: ...

    async def purge_completed(self, now: datetime) -> None: ...
