"""PostgreSQL store for handoff documents (0107)."""

from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .handoff_documents_protocol import HandoffDocument
from .protocol import UnitOfWork
from .registry import tenant_query
from .tasks_protocol import TaskNotFound

_COLUMNS = "id,task_id,name,body,trust,created_at"
_ADD = (
    "INSERT INTO public.handoff_documents(owner_kind,owner_id,id,task_id,name,body,trust,created_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7)"
)
_GET = "SELECT " + _COLUMNS + " FROM public.handoff_documents WHERE owner_id=$1 AND id=$2"
_OF_TASK = (
    "SELECT "
    + _COLUMNS
    + " FROM public.handoff_documents WHERE owner_id=$1 AND task_id=$2 ORDER BY created_at,id"
)


def _document(row: asyncpg.Record) -> HandoffDocument:
    return HandoffDocument(
        row["id"], row["task_id"], row["name"], row["body"], row["trust"], row["created_at"]
    )


class PostgresHandoffDocumentStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def add(
        self, ctx: TenantContext, document: HandoffDocument, *, work: UnitOfWork | None = None
    ) -> None:
        d = document
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            try:
                async with conn.transaction():
                    await conn.execute(
                        _ADD, ctx.user_id, d.id, d.task_id, d.name, d.body, d.trust, d.created_at
                    )
            except asyncpg.ForeignKeyViolationError:
                raise TaskNotFound from None

    @tenant_query
    async def get(self, ctx: TenantContext, document_id: UUID) -> HandoffDocument | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, document_id)
        return None if row is None else _document(row)

    @tenant_query
    async def of_task(self, ctx: TenantContext, task_id: UUID) -> list[HandoffDocument]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_OF_TASK, ctx.user_id, task_id)
        return [_document(row) for row in rows]
