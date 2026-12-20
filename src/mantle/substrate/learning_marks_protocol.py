"""Learning annotations, edit suggestions and additions (m31 §2.6, §4.7; L-06).

Annotations are private to their owner. Edits wait as suggestions until kept; keeping replaces
the block and keeps its original so it can be reverted. Rows of other accounts raise
``LearningNotFound``.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .learning_protocol import LearningNotFound

type MarkKind = Literal["highlight", "comment", "ink", "pin"]
type EditState = Literal["pending", "kept", "reverted", "dismissed"]
type AdditionState = Literal["draft", "body", "note"]


@dataclass(frozen=True, slots=True)
class Annotation:
    id: UUID
    book_id: UUID
    anchor: JsonObject
    kind: MarkKind
    color: str = "yellow"
    body: str = ""
    ink: tuple[JsonObject, ...] = ()
    replies: tuple[JsonObject, ...] = ()
    section_revision: int = 1
    orphaned: bool = False
    version: int = 1
    created_at: datetime | None = None

    def section_id(self) -> UUID:
        value = self.anchor.get("section_id")
        if not isinstance(value, str):
            raise LearningNotFound
        try:
            return UUID(value)
        except ValueError:
            raise LearningNotFound from None


@dataclass(frozen=True, slots=True)
class Edit:
    id: UUID
    section_id: UUID
    block_idx: int
    original: JsonObject
    """The block as it was, so keeping can be reverted."""
    edited: str
    source: str = "user"
    instruction: str | None = None
    reason: str = ""
    auto: bool = False
    state: EditState = "pending"
    decided_at: datetime | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Addition:
    id: UUID
    section_id: UUID
    after_block_idx: int
    text: str
    state: AdditionState = "draft"
    created_at: datetime | None = None
    extra: JsonObject = field(default_factory=dict)


class MarkStore(Protocol):
    async def annotations(self, ctx: TenantContext, book_id: UUID) -> list[Annotation]: ...

    async def save_annotation(
        self, ctx: TenantContext, item: Annotation, now: datetime, *, expected: int | None = None
    ) -> Annotation: ...

    async def delete_annotation(
        self, ctx: TenantContext, annotation_id: UUID, *, expected: int | None = None
    ) -> None: ...

    async def edits(self, ctx: TenantContext, section_id: UUID) -> list[Edit]: ...

    async def get_edit(self, ctx: TenantContext, edit_id: UUID) -> Edit: ...

    async def save_edit(self, ctx: TenantContext, item: Edit, now: datetime) -> Edit:
        """Insert or replace by id."""
        ...

    async def additions(self, ctx: TenantContext, section_id: UUID) -> list[Addition]: ...

    async def save_addition(
        self, ctx: TenantContext, item: Addition, now: datetime
    ) -> Addition: ...

    async def delete_addition(self, ctx: TenantContext, addition_id: UUID) -> None: ...
