"""Search across the records and memories the caller can read (M2-07)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import InvalidMemory
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import InvalidRecord

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1", tags=["search"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    422: {"model": ErrorEnvelope, "description": "Invalid search"},
    503: {"model": ErrorEnvelope, "description": "Search unavailable"},
}
type Kind = Literal["record", "memory", "message"]


class SearchHit(BaseModel):
    kind: Kind
    id: UUID
    scope_id: str
    title: str
    snippet: str
    updated_at: datetime
    conversation_id: UUID | None = None


class SearchReply(BaseModel):
    items: list[SearchHit]


class Stores:
    def __init__(
        self,
        records: PostgresRecordStore,
        memory: PostgresMemoryStore,
        conversations: PostgresConversationStore,
    ) -> None:
        self.records = records
        self.memory = memory
        self.conversations = conversations


async def stores(request: Request) -> Stores:
    database = await identity_database(request)
    clock: Clock = request.app.state.search_clock
    events = PostgresEventLog(database, clock)
    return Stores(
        PostgresRecordStore(database, events),
        PostgresMemoryStore(database, events),
        PostgresConversationStore(database, events),
    )


@router.get("/search", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def search(
    response: Response,
    principal: BrowserPrincipal,
    found: Annotated[Stores, Depends(stores)],
    q: Annotated[str, Query(min_length=1, max_length=500)],
    kinds: Annotated[list[Kind] | None, Query(max_length=3)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SearchReply:
    response.headers["Cache-Control"] = "no-store"
    wanted = set(kinds or ("record", "memory"))
    tenant = principal.tenant()
    hits: list[SearchHit] = []
    try:
        if "record" in wanted:
            for record in await found.records.search(tenant, q, limit=limit):
                text = " ".join(
                    str(value) for value in record.body.values() if isinstance(value, str)
                )
                hits.append(
                    SearchHit(
                        kind="record",
                        id=record.id,
                        scope_id=record.scope_id,
                        title=record.title,
                        snippet=text[:200],
                        updated_at=record.updated_at,
                    )
                )
        if "memory" in wanted:
            for item in await found.memory.search(tenant, q, limit=limit):
                hits.append(
                    SearchHit(
                        kind="memory",
                        id=item.id,
                        scope_id=item.scope_id,
                        title=item.summary or item.content[:80],
                        snippet=item.content[:200],
                        updated_at=item.updated_at,
                    )
                )
        if "message" in wanted:
            scopes: dict[UUID, str] = {}
            for message in await found.conversations.search(tenant, q, limit=limit):
                if message.conversation_id not in scopes:
                    conversation = await found.conversations.get(tenant, message.conversation_id)
                    if conversation is None:
                        continue
                    scopes[message.conversation_id] = conversation.scope_id
                hits.append(
                    SearchHit(
                        kind="message",
                        id=message.id,
                        scope_id=scopes[message.conversation_id],
                        title=message.text.split("\n", 1)[0][:80],
                        snippet=message.text[:200],
                        updated_at=message.edited_at or message.created_at,
                        conversation_id=message.conversation_id,
                    )
                )
    except (InvalidRecord, InvalidMemory):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid search", status_code=422) from None
    return SearchReply(items=hits[: limit * 3])


def install(app: FastAPI, *, clock: Clock) -> None:
    app.state.search_clock = clock
    app.include_router(router)
