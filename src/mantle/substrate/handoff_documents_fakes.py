"""In-memory handoff documents."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .handoff_documents_protocol import HandoffDocument
from .protocol import UnitOfWork
from .tasks_protocol import TaskNotFound


class InMemoryHandoffDocumentStore:
    def __init__(self, owns: Callable[[TenantContext, UUID], Awaitable[bool]]) -> None:
        self._owns = owns
        self.rows: dict[tuple[UUID, UUID], HandoffDocument] = {}

    async def add(
        self, ctx: TenantContext, document: HandoffDocument, *, work: UnitOfWork | None = None
    ) -> None:
        if not await self._owns(ctx, document.task_id):
            raise TaskNotFound
        self.rows[ctx.user_id, document.id] = document

    async def get(self, ctx: TenantContext, document_id: UUID) -> HandoffDocument | None:
        return self.rows.get((ctx.user_id, document_id))

    async def of_task(self, ctx: TenantContext, task_id: UUID) -> list[HandoffDocument]:
        rows = [
            d for (owner, _), d in self.rows.items() if (owner, d.task_id) == (ctx.user_id, task_id)
        ]
        return sorted(rows, key=lambda d: (d.created_at, d.id))
