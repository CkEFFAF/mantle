"""Long texts one bot gives another with a piece of work (0015 §4.1)."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel

from .protocol import UnitOfWork

MAX_DOCUMENT_CHARS = 200_000


@dataclass(frozen=True, slots=True)
class HandoffDocument:
    id: UUID
    task_id: UUID
    """The task that came with it."""
    name: str
    body: str = field(repr=False)
    trust: TrustLevel
    created_at: datetime

    def __post_init__(self) -> None:
        if (
            not 1 <= len(self.name) <= 200
            or not 1 <= len(self.body) <= MAX_DOCUMENT_CHARS
            or "\x00" in self.name + self.body
            or self.trust not in ("internal", "untrusted")
        ):
            raise ValueError("Invalid handoff document")


class HandoffDocumentStore(Protocol):
    async def add(
        self, ctx: TenantContext, document: HandoffDocument, *, work: UnitOfWork | None = None
    ) -> None:
        """Raises ``TaskNotFound`` for a task of someone else."""
        ...

    async def get(self, ctx: TenantContext, document_id: UUID) -> HandoffDocument | None: ...

    async def of_task(self, ctx: TenantContext, task_id: UUID) -> list[HandoffDocument]: ...
