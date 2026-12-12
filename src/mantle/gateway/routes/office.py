"""Browser-only Office launch and server-rendered PDF previews."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from mantle.auth.sessions import browser_session_id
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.files.office import Office
from mantle.files.office_access import Access, issue
from mantle.files.office_discovery import InvalidDiscovery, action_url
from mantle.files.office_preview import get_preview, request_preview
from mantle.files.office_proof import Editor
from mantle.substrate.library_protocol import Missing, StorageUnavailable

from ..authentication import BrowserPrincipal
from . import wopi
from .library import _BINARY, _ERRORS, _READ, Entry, Service, stream_content

router = APIRouter(prefix="/v1", tags=["office"])


class OfficeOptions(BaseModel):
    editor: bool
    preview: bool


class OpenOffice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: UUID
    mode: Literal["edit", "view"]


class OfficeLaunch(BaseModel):
    action: str
    access_token: str = Field(repr=False)
    access_token_ttl: int


class RenderOffice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: UUID
    retry: bool = False


class PreviewStatus(BaseModel):
    state: Literal["pending", "failed", "ready"]
    size: int | None


@router.get("/office", responses=_ERRORS, openapi_extra=_READ)
async def office_options(
    request: Request, principal: BrowserPrincipal, response: Response
) -> OfficeOptions:
    response.headers["Cache-Control"] = "private, no-store"
    state = request.app.state
    return OfficeOptions(editor=state.office_editor is not None, preview=state.office_preview)


@router.post("/library/{item_id}/office", responses=_ERRORS, openapi_extra=_READ)
async def open_office(
    body: OpenOffice,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    entry: Entry,
    lib: Service,
) -> OfficeLaunch:
    editor: Editor | None = request.app.state.office_editor
    if not editor:
        raise StorageUnavailable
    access = Access(
        lib.user, entry.id, browser_session_id(principal), lib.ids(), body.mode == "edit"
    )
    launch = issue(request.app.state.secrets.token_hmac_key, lib.clock, access)
    file = await Office(lib, access).open(
        body.version, datetime.fromtimestamp(launch.access_token_ttl // 1000, UTC)
    )
    try:
        discovery = await editor.discovery()
        action = action_url(
            discovery.data,
            editor.url,
            editor.public,
            entry.id,
            file.item.name.rsplit(".", 1)[-1],
            body.mode,
        )
    except InvalidDiscovery:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Office editor unavailable", status_code=503
        ) from None
    response.headers["Referrer-Policy"] = "no-referrer"
    return OfficeLaunch(
        action=action,
        access_token=launch.access_token.get_secret_value(),
        access_token_ttl=launch.access_token_ttl,
    )


@router.post(
    "/library/{item_id}/office/preview",
    responses={**_ERRORS, 202: {"model": PreviewStatus}},
    openapi_extra=_READ,
)
async def render_office(
    body: RenderOffice,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    entry: Entry,
    lib: Service,
) -> PreviewStatus:
    if not request.app.state.office_preview:
        raise StorageUnavailable
    row = await request_preview(lib, entry.id, body.version, retry=body.retry)
    if row.state == "pending":
        response.status_code = 202
        return PreviewStatus(state="pending", size=None)
    return await preview_status(body.version, principal, entry, lib)


@router.get("/library/{item_id}/office/preview", responses=_ERRORS, openapi_extra=_READ)
async def preview_status(
    version: UUID, principal: BrowserPrincipal, entry: Entry, lib: Service
) -> PreviewStatus:
    row, blob = await get_preview(lib, entry.id, version)
    return PreviewStatus(state=row.state, size=blob.size if blob else None)


@router.get(
    "/library/{item_id}/office/preview/content",
    response_class=StreamingResponse,
    responses={
        **_ERRORS,
        200: {"content": _BINARY},
        206: {"content": _BINARY},
        416: {"model": ErrorEnvelope},
    },
    openapi_extra=_READ,
)
async def office_pdf(
    version: UUID,
    request: Request,
    principal: BrowserPrincipal,
    entry: Entry,
    lib: Service,
    byte_request: Annotated[str | None, Header(alias="Range")] = None,
) -> StreamingResponse:
    _, blob = await get_preview(lib, entry.id, version)
    if not blob:
        raise Missing
    return await stream_content(lib, request, blob, entry.name + ".pdf", byte_request)


def install(app: FastAPI, config: Settings, clock: Clock) -> None:
    app.state.office_editor = (
        Editor(config.office_url, config.public_url, clock)
        if config.office_url and config.public_url
        else None
    )
    app.state.office_slots = asyncio.Semaphore(2)
    app.state.office_preview = config.office_preview_enabled
    app.include_router(router)
    app.include_router(wopi.router)
