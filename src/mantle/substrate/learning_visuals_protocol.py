"""Learning visuals (diagram specs with explanations) and blackboard lessons (m31 §2.4; L-07, L-08).

Agent-made visuals start as candidates and enter the library only when the user approves them.
Rows of other accounts raise ``LearningNotFound``.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type VisualKind = Literal["flow", "lab", "structure", "sequence"]
type VisualStatus = Literal["candidate", "approved", "rejected"]


@dataclass(frozen=True, slots=True)
class Visual:
    id: UUID
    space_id: UUID
    key: str
    title: str
    kind: VisualKind
    spec: JsonObject
    explanation: JsonObject
    node_ids: tuple[UUID, ...] = ()
    origin: str = "agent"
    executor: str = ""
    status: VisualStatus = "candidate"
    reject_reason: str = ""
    version: int = 1
    created_at: datetime | None = None
    replaces: UUID | None = None
    """The approved visual this candidate is a new version of."""


@dataclass(frozen=True, slots=True)
class Lesson:
    id: UUID
    section_id: UUID
    title: str
    beats: tuple[JsonObject, ...]
    version: int = 1


class VisualStore(Protocol):
    async def visuals(
        self,
        ctx: TenantContext,
        space_id: UUID | None = None,
        *,
        status: VisualStatus | None = None,
    ) -> list[Visual]: ...

    async def get_visual(self, ctx: TenantContext, visual_id: UUID) -> Visual: ...

    async def save_visual(
        self,
        ctx: TenantContext,
        visual: Visual,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Visual: ...

    async def replace_visual(
        self, ctx: TenantContext, candidate: Visual, now: datetime, *, expected: int
    ) -> Visual:
        """Give the approved visual the candidate's content and drop the candidate.

        The approved one keeps its id and key, so sections that show it show the new version.
        """
        ...

    async def lessons(self, ctx: TenantContext, section_id: UUID) -> list[Lesson]: ...

    async def save_lesson(
        self, ctx: TenantContext, lesson: Lesson, now: datetime, *, expected: int | None = None
    ) -> Lesson: ...

    async def delete_lesson(self, ctx: TenantContext, lesson_id: UUID) -> None: ...
