"""Private research provenance for the learning workspace (m31 §4.16)."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_protocol import (
    SOURCE_TEXT_LIMIT,
    InvalidLearning,
    LearningConflict,
    Source,
    check_source,
)

type Kind = Literal["doc", "finding"]
LIMIT = 200
CHAPTER_LIMIT = 50


@dataclass(frozen=True, slots=True)
class Material:
    kind: Kind
    key: UUID
    title: str
    revision: int
    onboarding: bool
    snapshot_version_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Origin:
    source_id: UUID
    project_id: str
    kind: Kind
    key: UUID
    revision: int
    current_revision: int | None
    updated: bool = False


@dataclass(frozen=True, slots=True)
class ChapterRef:
    """An owned, finalized chapter and the research revision its source captured."""

    book_id: UUID
    book_title: str
    chapter_id: UUID
    chapter_idx: int
    chapter_title: str
    source_id: UUID
    revision: int


def snapshot(
    material: Material,
    text: str,
    revision: int,
    snapshot_version_id: UUID | None,
    space_id: UUID,
    source_id: UUID,
) -> Source:
    if revision != material.revision or snapshot_version_id != material.snapshot_version_id:
        raise LearningConflict(material.revision)
    if len(text) > SOURCE_TEXT_LIMIT:
        raise InvalidLearning("text")
    # Same owner-wide whitespace-insensitive deduplication as learning.sources.digest.
    digest = hashlib.sha256("".join(text.split()).encode()).hexdigest()
    source = Source(source_id, material.title.strip(), "research", text, digest, space_id)
    check_source(source)
    return source


class LearningResearchStore(Protocol):
    async def materials(self, ctx: TenantContext, project_id: str) -> list[Material]:
        """List importable metadata only. Project is an owned active scope id."""
        ...

    async def import_source(
        self,
        ctx: TenantContext,
        project_id: str,
        kind: Kind,
        key: UUID,
        revision: int,
        space_id: UUID,
        source_id: UUID,
        now: datetime,
        *,
        snapshot_version_id: UUID | None = None,
    ) -> Source:
        """Recheck the selected revision and insert an immutable private snapshot and origin."""
        ...

    async def origins(self, ctx: TenantContext, space_id: UUID) -> list[Origin]:
        """Missing or no longer eligible objects have no current revision."""
        ...

    async def chapters(
        self, ctx: TenantContext, project_id: str, kind: Kind, key: UUID
    ) -> list[ChapterRef]:
        """One entry per finalized citing chapter, using its newest matching import."""
        ...
