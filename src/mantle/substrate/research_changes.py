"""Metadata-only research invalidations. Always share the mutation transaction."""

from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database, DatabaseUnitOfWork
from .events_protocol import EventActor, EventDraft, EventLog
from .protocol import Owner

_VARIANT_SCOPE = (
    "SELECT i.scope_id FROM public.research_variants v"
    " JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.owner_kind=v.owner_kind"
    " AND i.id=v.idea_id WHERE v.owner_id=$1 AND v.id=$2"
)


class ResearchChanges:
    def __init__(self, database: Database, events: EventLog | None = None) -> None:
        self._db = database
        self._changes = events

    async def _variant_scope(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, variant_id: UUID
    ) -> str:
        conn = unit.connection_for(self._db, ctx)
        scope = await conn.fetchval(_VARIANT_SCOPE, ctx.user_id, variant_id)
        assert isinstance(scope, str)
        return scope

    async def _changed(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        scope: str,
        kind: str,
        subject: UUID | None = None,
        *,
        end_reason: str | None = None,
        revision: int | None = None,
    ) -> None:
        if self._changes is None:
            return
        payload: JsonObject = {}
        if subject is not None:
            payload["id"] = str(subject)
        if end_reason is not None:
            payload["end_reason"] = end_reason
        if revision is not None:
            payload["revision"] = revision
        draft = EventDraft(
            owner=Owner.user(ctx.user_id),
            actor=EventActor("system", None, "internal"),
            type=kind,
            scope_id=scope,
            payload=payload,
        )
        await self._changes.append(ctx, draft, uow=unit)
