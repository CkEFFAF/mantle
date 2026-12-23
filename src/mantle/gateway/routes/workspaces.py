"""Personal workspace defaults and ordered bot membership (m35)."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from mantle.context.workspaces import ResolvedSetting, WorkspaceSettings
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.models.routing import PROFILES
from mantle.substrate.automation_overview import PostgresAutomationOverviewStore
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationNotFound
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.rooms import PostgresRoomStore
from mantle.substrate.rooms_protocol import RoomNotFound
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_protocol import (
    InvalidScope,
    ScopeExists,
    ScopeForbidden,
    ScopeNotFound,
)
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import (
    BUILTINS,
    InvalidSetting,
    LimitExceeded,
    NotFound,
    VersionConflict,
    WorkspaceBot,
)
from mantle.workspaces.automation import AutomationOverview, AutomationOverviewService
from mantle.workspaces.manager import WorkspaceManager
from mantle.workspaces.service import WorkspaceBootstrap, WorkspaceState

from ..authentication import BrowserPrincipal, identity_database
from ..supervision import tenant_of

router = APIRouter(tags=["workspaces"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Workspace or reference unavailable"},
    409: {"model": ErrorEnvelope, "description": "Workspace has changed or limit reached"},
    422: {"model": ErrorEnvelope, "description": "Invalid workspace"},
    503: {"model": ErrorEnvelope, "description": "Storage unavailable"},
}
_STANDARD = {"x-mantle-idempotent": False}
Version = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
Position = Annotated[int, Field(strict=True, ge=0, le=10000)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateWorkspace(_Body):
    key: str = Field(max_length=26)
    title: str = Field(min_length=1, max_length=20)
    icon: str = Field(default="folder", max_length=24)
    idx: Position | None = None
    hidden: StrictBool = False
    settings: JsonObject = Field(default_factory=dict)


class PatchWorkspace(_Body):
    if_version: Version
    title: str | None = Field(default=None, min_length=1, max_length=20)
    icon: str | None = Field(default=None, max_length=24)
    idx: Position | None = None
    hidden: StrictBool | None = None
    settings: JsonObject | None = None


class Member(_Body):
    bot_id: UUID
    primary: StrictBool = False


class ReplaceBots(_Body):
    if_version: Version
    bots: list[Member] = Field(max_length=500)


class WorkspaceReply(_Body):
    key: str
    title: str
    scope_id: str
    hub_id: str
    bot_ids: list[UUID]
    group_id: UUID | None
    created: list[str]
    id: UUID
    icon: str
    idx: int
    hidden: bool
    version: int
    settings: JsonObject
    bots: list[WorkspaceBot]
    pending: int
    running: int
    automations: int


def _reply(state: WorkspaceState) -> WorkspaceReply:
    row = state.workspace
    return WorkspaceReply(
        key=state.key,
        title=row.title,
        scope_id=state.scope_id,
        hub_id=state.hub_id,
        bot_ids=list(state.bot_ids),
        group_id=state.group_id,
        created=list(state.created),
        id=row.id,
        icon=row.icon,
        idx=row.idx,
        hidden=row.hidden,
        version=row.version,
        settings=row.settings,
        bots=list(row.bots),
        pending=sum(m.pending for m in row.bots),
        running=sum(m.running for m in row.bots),
        automations=sum(m.automations for m in row.bots),
    )


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (NotFound, ScopeNotFound, ScopeForbidden, ConversationNotFound):
        raise MantleError(ErrorCode.NOT_FOUND, "Workspace unavailable", status_code=404) from None
    except (VersionConflict, ScopeExists):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Workspace changed", status_code=409
        ) from None
    except LimitExceeded:
        raise MantleError(
            ErrorCode.QUOTA_EXCEEDED, "Workspace limit reached", status_code=409
        ) from None
    except (InvalidSetting, InvalidScope):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid workspace settings", status_code=422
        ) from None


def _settings(db: Database, events: PostgresEventLog) -> WorkspaceSettings:
    return WorkspaceSettings(
        PostgresScopeStore(db, events),
        PostgresRoutingStore(db),
        PostgresChannelStore(db, events),
        PROFILES,
    )


async def manager(request: Request, response: Response) -> WorkspaceManager:
    response.headers["Cache-Control"] = "no-store"
    database = await identity_database(request)
    clock: Clock = request.app.state.workspace_clock
    ids: IdSource = request.app.state.workspace_ids
    events = PostgresEventLog(database, clock)
    store = PostgresWorkspaceStore(database)
    scopes = PostgresScopeStore(database, events)
    bootstrap = WorkspaceBootstrap(
        scopes,
        PostgresBotStore(database, events),
        PostgresTemplateStore(database),
        PostgresConversationStore(database, events),
        ids,
        clock.now,
        store,
    )
    settings = _settings(database, events)
    return WorkspaceManager(
        store, scopes, bootstrap, clock, ids, database.unit_of_work, settings.validate
    )


Manager = Annotated[WorkspaceManager, Depends(manager)]


@router.get("/v1/workspaces", openapi_extra=_STANDARD, responses=_ERRORS)
async def list_workspaces(principal: BrowserPrincipal, service: Manager) -> list[WorkspaceReply]:
    """Seed the three configuration records on first access, without creating bots or chats."""
    with _errors():
        rows = await service.bootstrap.ensure(principal.tenant(), create=False)
    return [_reply(state) for state in rows]


@router.post(
    "/v1/workspaces/bootstrap", openapi_extra={"x-mantle-idempotent": True}, responses=_ERRORS
)
async def bootstrap_workspaces(
    principal: BrowserPrincipal, service: Manager
) -> list[WorkspaceReply]:
    """Provision dedicated bots and matching group chats without undoing manual changes."""
    with _errors():
        rows = await service.bootstrap.ensure(principal.tenant())
    return [_reply(state) for state in rows]


@router.post("/v1/workspaces", status_code=201, openapi_extra=_STANDARD, responses=_ERRORS)
async def create_workspace(
    body: CreateWorkspace, principal: BrowserPrincipal, service: Manager
) -> WorkspaceReply:
    with _errors():
        return _reply(
            await service.create(
                principal.tenant(),
                key=body.key,
                title=body.title,
                icon=body.icon,
                idx=body.idx,
                hidden=body.hidden,
                settings=body.settings,
            )
        )


@router.patch("/v1/workspaces/{workspace_id}", openapi_extra=_STANDARD, responses=_ERRORS)
async def patch_workspace(
    workspace_id: UUID, body: PatchWorkspace, principal: BrowserPrincipal, service: Manager
) -> WorkspaceReply:
    with _errors():
        if not body.model_fields_set - {"if_version"} or any(
            getattr(body, field) is None for field in body.model_fields_set
        ):
            raise InvalidSetting
        return _reply(
            await service.patch(
                principal.tenant(),
                workspace_id,
                body.if_version,
                title=body.title,
                icon=body.icon,
                idx=body.idx,
                hidden=body.hidden,
                settings=body.settings,
            )
        )


@router.put("/v1/workspaces/{workspace_id}/bots", openapi_extra=_STANDARD, responses=_ERRORS)
async def replace_bots(
    workspace_id: UUID,
    body: ReplaceBots,
    request: Request,
    principal: BrowserPrincipal,
    service: Manager,
) -> WorkspaceReply:
    with _errors():
        bots = tuple(WorkspaceBot(b.bot_id, b.primary) for b in body.bots)
        state = await service.members(principal.tenant(), workspace_id, body.if_version, bots)
    if state.group_id is not None:  # People sharing the group see its bots too.
        database = await identity_database(request)
        clock: Clock = request.app.state.workspace_clock
        rooms = PostgresRoomStore(database, PostgresEventLog(database, clock), tenant_of)
        with suppress(RoomNotFound):
            await rooms.publish(principal.tenant(), state.group_id, clock.now())
    return _reply(state)


@router.delete(
    "/v1/workspaces/{workspace_id}", status_code=204, openapi_extra=_STANDARD, responses=_ERRORS
)
async def delete_workspace(
    workspace_id: UUID,
    if_version: Annotated[int, Query(ge=1, le=2**31 - 1)],
    principal: BrowserPrincipal,
    service: Manager,
) -> Response:
    with _errors():
        await service.delete(principal.tenant(), workspace_id, if_version)
    return Response(status_code=204)


class EffectiveReply(_Body):
    workspace: UUID | None
    version: int | None
    settings: dict[str, ResolvedSetting]


@router.get("/v1/settings/effective", openapi_extra=_STANDARD, responses=_ERRORS)
async def effective_settings(
    request: Request,
    principal: BrowserPrincipal,
    service: Manager,
    workspace: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
) -> EffectiveReply:
    """With no workspace, resolve the personal layer above the instance defaults."""
    ctx = principal.tenant()
    db = await identity_database(request)
    events = PostgresEventLog(db, request.app.state.workspace_clock)
    item = None
    with _errors():
        if workspace is not None:
            rows = await service.store.list_workspaces(ctx)
            if not rows and workspace in ("research", "learning", "daily"):
                rows = [s.workspace for s in await service.bootstrap.ensure(ctx, create=False)]
            item = next((r for r in rows if workspace in (r.key, str(r.id))), None)
            if item is None:
                raise NotFound
        resolved = await _settings(db, events).effective(
            ctx,
            PostgresInboxStore(db, events),
            item,
            connectors=PostgresConnectorStore(
                db, events, request.app.state.credential_cipher, request.app.state.workspace_ids
            ),
        )
    return EffectiveReply(
        workspace=item.id if item else None,
        version=item.version if item else None,
        settings=resolved,
    )


@router.get("/v1/automation/overview", openapi_extra=_STANDARD, responses=_ERRORS)
async def automation_overview(
    request: Request,
    principal: BrowserPrincipal,
    service: Manager,
    workspace: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
) -> AutomationOverview:
    """Return an owner-only snapshot, without expanding trigger inputs or reminder notes."""
    ctx = principal.tenant()
    overview = AutomationOverviewService(
        PostgresAutomationOverviewStore(await identity_database(request))
    )
    with _errors():
        try:
            return await overview.overview(ctx, workspace)
        except NotFound:
            if workspace not in BUILTINS:
                raise
            # A direct link may precede the user's first visit to the workspace list.
            await service.bootstrap.ensure(ctx, create=False)
            return await overview.overview(ctx, workspace)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.workspace_clock = clock
    app.state.workspace_ids = ids
    app.include_router(router)
