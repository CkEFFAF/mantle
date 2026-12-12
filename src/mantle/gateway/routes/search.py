"""Session-scoped global search, including the M2 text sources."""

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import InvalidMemory
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import InvalidRecord
from mantle.substrate.search import PostgresDirectory
from mantle.substrate.search_protocol import Directory

from ..authentication import BrowserPrincipal, identity_database
from ..search_coordinator import ALL_KINDS, Kind, SearchHit, SearchReply, combined, rank

router = APIRouter(prefix="/v1", tags=["search"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    422: {"model": ErrorEnvelope, "description": "Invalid search"},
    503: {"model": ErrorEnvelope, "description": "Search unavailable"},
}


class Stores:
    def __init__(self, db: Database, clock: Clock, *, expanded: bool):
        events = PostgresEventLog(db, clock)
        self.records = PostgresRecordStore(db, events)
        self.memory = PostgresMemoryStore(db, events)
        self.conversations = PostgresConversationStore(db, events)
        self.users = PostgresAuthStore(db)
        self.directory: Directory = PostgresDirectory(db)
        self.clock = clock
        self.expanded = expanded

    async def lookup(
        self, tenant: TenantContext, kind: Kind, q: str, limit: int
    ) -> list[SearchHit]:
        if kind in ("file", "task", "bot", "user"):
            names = await self.directory.lookup(tenant, kind, q, limit)
            hits = [
                SearchHit(
                    kind=kind,
                    id=row.id,
                    scope_id=row.scope_id,
                    title=row.title,
                    snippet=row.snippet,
                    updated_at=row.updated_at,
                    path=row.path,
                    trust="untrusted" if kind == "file" else None,
                )
                for row in names
            ]
            if kind == "user":
                # Only the caller's own account is read from auth.
                owner = await self.users.user_by_id(tenant.user_id)
                if owner and owner.status == "active" and q.lower() in owner.username.lower():
                    hits.append(
                        SearchHit(
                            kind="user",
                            id=owner.id,
                            title=owner.username,
                            snippet="",
                            scope_id=f"user:{owner.id}",
                            updated_at=owner.created_at,
                        )
                    )
                return rank(q, hits, limit)
            return hits
        hits = []
        if kind == "record":
            for record in await self.records.search(tenant, q, limit=limit):
                text = " ".join(v for v in record.body.values() if isinstance(v, str))
                hits.append(
                    SearchHit(
                        kind="record",
                        id=record.id,
                        scope_id=record.scope_id,
                        title=record.title,
                        snippet=text[:200],
                        updated_at=record.updated_at,
                        record_type=record.type,
                        trust=content_trust(record.trust, record.provenance, reader=tenant.user_id),
                    )
                )
        elif kind == "memory":
            for item in await self.memory.search(tenant, q, limit=limit, at=self.clock.now()):
                hits.append(
                    SearchHit(
                        kind="memory",
                        id=item.id,
                        scope_id=item.scope_id,
                        title=item.summary or item.content[:80],
                        snippet=item.content[:200],
                        updated_at=item.updated_at,
                        trust=content_trust(item.trust, item.provenance, reader=tenant.user_id),
                    )
                )
        else:
            for message in await self.conversations.search(tenant, q, limit=limit):
                if message.search_scope is None:
                    continue
                hits.append(
                    SearchHit(
                        kind="message",
                        id=message.id,
                        scope_id=message.search_scope,
                        trust=message.trust_for(tenant.user_id),
                        title=message.text.split("\n", 1)[0][:80],
                        snippet=message.text[:200],
                        updated_at=message.edited_at or message.created_at,
                        conversation_id=message.conversation_id,
                    )
                )
        return hits


async def stores(request: Request) -> Stores:
    state = request.app.state
    return Stores(
        await identity_database(request), state.search_clock, expanded=state.search_expanded
    )


@router.get("/search", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def search(
    response: Response,
    principal: BrowserPrincipal,
    found: Annotated[Stores, Depends(stores)],
    q: Annotated[str, Query(min_length=1, max_length=500)],
    kinds: Annotated[list[Kind] | None, Query(max_length=7)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SearchReply:
    response.headers["Cache-Control"] = "private, no-store"
    q = q.strip()
    wanted: tuple[Kind, ...] = (
        tuple(kinds) if kinds else (ALL_KINDS if found.expanded else ("record", "memory"))
    )
    if (
        not q
        or "\0" in q
        or (not found.expanded and not set(wanted) <= {"message", "record", "memory"})
    ):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid search", status_code=422)
    tenant = principal.tenant()

    async def lookup(kind: Kind) -> list[SearchHit]:
        return await found.lookup(tenant, kind, q, limit)

    try:
        return await combined(q, wanted, limit if found.expanded else limit * 3, lookup)
    except (InvalidRecord, InvalidMemory):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid search", status_code=422) from None


def install(app: FastAPI, *, clock: Clock, expanded: bool = False) -> None:
    app.state.search_clock = clock
    app.state.search_expanded = expanded
    app.include_router(router)
