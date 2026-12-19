"""Workspaces: research, learning and daily with their dedicated bots and group chats (0007, m35)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict

from mantle.core.errors import ErrorEnvelope
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.scopes import PostgresScopeStore
from mantle.workspaces.service import WorkspaceBootstrap, WorkspaceState

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(tags=["workspaces"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    503: {"model": ErrorEnvelope, "description": "Storage unavailable"},
}


class WorkspaceReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    title: str
    scope_id: str
    hub_id: str
    bot_ids: list[UUID]
    group_id: UUID | None
    created: list[str]


def _reply(state: WorkspaceState) -> WorkspaceReply:
    return WorkspaceReply(
        key=state.key,
        title=state.title,
        scope_id=state.scope_id,
        hub_id=state.hub_id,
        bot_ids=list(state.bot_ids),
        group_id=state.group_id,
        created=list(state.created),
    )


async def bootstrap(request: Request) -> WorkspaceBootstrap:
    database = await identity_database(request)
    clock: Clock = request.app.state.workspace_clock
    ids: IdSource = request.app.state.workspace_ids
    events = PostgresEventLog(database, clock)
    return WorkspaceBootstrap(
        PostgresScopeStore(database, events),
        PostgresBotStore(database, events),
        PostgresTemplateStore(database),
        PostgresConversationStore(database, events),
        ids,
        clock.now,
    )


Bootstrap = Annotated[WorkspaceBootstrap, Depends(bootstrap)]


@router.get("/v1/workspaces", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def list_workspaces(
    response: Response, principal: BrowserPrincipal, service: Bootstrap
) -> list[WorkspaceReply]:
    """The three workspaces as they exist now; nothing is created."""
    response.headers["Cache-Control"] = "no-store"
    return [_reply(state) for state in await service.ensure(principal.tenant(), create=False)]


@router.post(
    "/v1/workspaces/bootstrap", openapi_extra={"x-mantle-idempotent": True}, responses=_ERRORS
)
async def bootstrap_workspaces(
    principal: BrowserPrincipal, service: Bootstrap
) -> list[WorkspaceReply]:
    """Provision whatever is missing: domain scopes, hub projects, dedicated bots and group chats.

    Called after sign-up and on every studio start; repeated calls change nothing once complete.
    """
    return [_reply(state) for state in await service.ensure(principal.tenant(), create=True)]


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.workspace_clock = clock
    app.state.workspace_ids = ids
    app.include_router(router)
