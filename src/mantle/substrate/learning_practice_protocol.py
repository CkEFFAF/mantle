"""Learning practice: reviews (FSRS), Feynman checks, interviews, evidence (m31 §2.5, L-10).

Mastery is computed from evidence and links, never stored as a writable level. Rows of other
accounts raise ``LearningNotFound``.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type EvidenceKind = Literal[
    "link_confirmed", "angles", "feynman_pass", "review", "interview_pass", "exam_pass", "exam_fail"
]


@dataclass(frozen=True, slots=True)
class ReviewState:
    node_id: UUID
    stability: float = 0.0
    difficulty: float = 0.0
    last_review_at: datetime | None = None
    due_at: datetime | None = None
    reps: int = 0
    lapses: int = 0
    history: tuple[JsonObject, ...] = ()


@dataclass(frozen=True, slots=True)
class Feynman:
    id: UUID
    node_id: UUID
    question: str
    chain: tuple[JsonObject, ...]
    """Each ring: ``{text, node_id, keys: [..]}``."""
    attempts: tuple[JsonObject, ...] = ()
    version: int = 1


@dataclass(frozen=True, slots=True)
class Interview:
    id: UUID
    node_id: UUID
    question: str
    chain: tuple[JsonObject, ...]
    turns: tuple[JsonObject, ...] = ()
    covered: tuple[int, ...] = ()
    passed: bool | None = None
    finished_at: datetime | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class Evidence:
    id: UUID
    node_id: UUID
    kind: EvidenceKind
    ref: JsonObject = field(default_factory=dict)
    at: datetime | None = None


class PracticeStore(Protocol):
    async def reviews(
        self, ctx: TenantContext, node_ids: tuple[UUID, ...] | None = None
    ) -> list[ReviewState]: ...

    async def save_review(self, ctx: TenantContext, state: ReviewState) -> ReviewState:
        """Upsert the node's review state (the node must be the user's)."""
        ...

    async def feynman(self, ctx: TenantContext, node_id: UUID) -> Feynman | None: ...

    async def get_feynman(self, ctx: TenantContext, feynman_id: UUID) -> Feynman: ...

    async def save_feynman(
        self, ctx: TenantContext, item: Feynman, now: datetime, *, expected: int | None = None
    ) -> Feynman: ...

    async def get_interview(self, ctx: TenantContext, interview_id: UUID) -> Interview: ...

    async def save_interview(
        self, ctx: TenantContext, item: Interview, now: datetime, *, expected: int | None = None
    ) -> Interview: ...

    async def add_evidence(self, ctx: TenantContext, item: Evidence) -> Evidence: ...

    async def evidence(
        self, ctx: TenantContext, node_ids: tuple[UUID, ...] | None = None
    ) -> list[Evidence]: ...
