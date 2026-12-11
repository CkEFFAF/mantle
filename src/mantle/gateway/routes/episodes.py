"""Browse active episodes and their original evidence under tenant and token scope."""

import base64
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation, covers
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, JsonObject
from mantle.core.trust import TrustLevel, content_trust, recorded_origin
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.episodes_protocol import Episode, EpisodeCursor, EpisodeKind, EpisodeStatus
from mantle.substrate.events import PostgresEventLog

from ..authentication import CurrentPrincipal, authorize_scope, identity_database

router = APIRouter(prefix="/v1/episodes", tags=["episodes"])
_READ = {"x-mantle-idempotent": False}
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "The token cannot read episodes"},
    404: {"model": ErrorEnvelope, "description": "Episode unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid episode query"},
    503: {"model": ErrorEnvelope, "description": "Episode storage unavailable"},
}


class EpisodeReply(BaseModel):
    id: UUID
    owner_kind: Literal["user", "group", "global"]
    owner_id: UUID
    scope_id: str
    source_kind: EpisodeKind
    source_id: UUID
    title: str
    summary: str
    started_at: datetime
    ended_at: datetime
    message_ids: tuple[UUID, ...]
    trust: TrustLevel
    provenance: JsonObject
    status: EpisodeStatus
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime


class EpisodeMessageReply(BaseModel):
    id: UUID
    role: str
    text: str
    created_at: datetime
    trust: TrustLevel


class EpisodeDetail(EpisodeReply):
    messages: list[EpisodeMessageReply]


class EpisodePage(BaseModel):
    items: list[EpisodeReply]
    next_cursor: str | None = None


def _reply(episode: Episode, reader: UUID) -> EpisodeReply:
    return EpisodeReply(
        id=episode.id,
        owner_kind=episode.owner.kind,
        owner_id=episode.owner.id,
        scope_id=episode.scope_id,
        source_kind=episode.source_kind,
        source_id=episode.source_id,
        title=episode.title,
        summary=episode.summary,
        started_at=episode.started_at,
        ended_at=episode.ended_at,
        message_ids=episode.message_ids,
        status=episode.status,
        trust=content_trust(episode.trust, episode.provenance, reader=reader),
        provenance=recorded_origin(episode.provenance, f"episode:{episode.id}"),
        last_used_at=episode.last_used_at,
        created_at=episode.created_at,
        updated_at=episode.updated_at,
    )


def _before(cursor: str) -> EpisodeCursor:
    try:
        raw = base64.b64decode(
            cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
        ).decode()
        at, key = raw.split("|", 1)
        ended = datetime.fromisoformat(at)
        if ended.utcoffset() is None:
            raise ValueError("Cursor must include a time zone")
        return ended, UUID(key)
    except ValueError:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid episode cursor", status_code=422
        ) from None


def _cursor(episode: Episode) -> str:
    return (
        base64.urlsafe_b64encode(f"{episode.ended_at.isoformat()}|{episode.id}".encode())
        .decode()
        .rstrip("=")
    )


def _token_patterns(principal: Principal) -> tuple[tuple[str, ...] | None, tuple[str, ...]]:
    if principal.kind is PrincipalKind.SESSION:
        return None, ()
    grants = [
        g
        for g in principal.grants
        if covers(g, g.scope_pattern.removesuffix("/**"), GrantOperation.MEMORY_RECALL, None)
    ]
    allowed = tuple(g.scope_pattern for g in grants if g.confirm == "never")
    if not allowed:
        raise MantleError(
            ErrorCode.SCOPE_FORBIDDEN, "Access token does not grant episode reads", status_code=403
        )
    return allowed, tuple(g.scope_pattern for g in grants if g.confirm != "never")


async def episode_store(request: Request) -> PostgresEpisodeStore:
    database = await identity_database(request)
    clock: Clock = request.app.state.conversation_clock
    return PostgresEpisodeStore(database, PostgresEventLog(database, clock))


Store = Annotated[PostgresEpisodeStore, Depends(episode_store)]


@router.get("", openapi_extra=_READ, responses=_ERRORS)
async def list_episodes(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: Store,
    scope: Annotated[str | None, Query(min_length=3, max_length=1024)] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=2000)] = None,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EpisodePage:
    if scope is not None:
        await authorize_scope(request, principal, GrantOperation.MEMORY_RECALL, scope)
    allowed, blocked = _token_patterns(principal)
    items = await store.page(
        principal.tenant(),
        scope=scope,
        query=q,
        before=None if cursor is None else _before(cursor),
        limit=limit + 1,
        scope_patterns=allowed,
        blocked_patterns=blocked,
    )
    response.headers["Cache-Control"] = "no-store"
    return EpisodePage(
        items=[_reply(item, principal.user_id) for item in items[:limit]],
        next_cursor=_cursor(items[limit - 1]) if len(items) > limit else None,
    )


def _unavailable() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Episode unavailable", status_code=404)


@router.get("/{episode_id}", openapi_extra=_READ, responses=_ERRORS)
async def episode_detail(
    episode_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: Store,
) -> EpisodeDetail:
    ctx = principal.tenant()
    found = await store.get(ctx, episode_id)
    if found is None:
        _unavailable()
    await authorize_scope(request, principal, GrantOperation.MEMORY_RECALL, found.scope_id)
    messages = [
        EpisodeMessageReply(
            id=item.message_id, role=item.role, text=item.text, created_at=item.at, trust=item.trust
        )
        for item in await store.evidence(ctx, episode_id)
        if item.message_id is not None
    ]
    # An edit can invalidate the episode while its message evidence is being fetched.
    if await store.get(ctx, episode_id) != found:
        _unavailable()
    response.headers["Cache-Control"] = "no-store"
    return EpisodeDetail(**_reply(found, principal.user_id).model_dump(), messages=messages)


def install(app: FastAPI) -> None:
    app.include_router(router)
