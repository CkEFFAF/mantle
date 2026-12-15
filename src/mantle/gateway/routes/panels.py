"""Session-only, account-owned bot dashboards. Never accept a delegated token."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.panels.service import PanelService
from mantle.substrate.bots_protocol import BotNotFound
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.panels import PostgresPanelStore
from mantle.substrate.panels_protocol import PanelLayout, PanelUpdate, Sidebar, StaleLayout

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(
    tags=["panels"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422, 429, 503)},
)
_META = {"x-mantle-idempotent": False}


async def service(request: Request) -> PanelService:
    db = await identity_database(request)
    state = request.app.state
    clock = state.task_clock
    return PanelService(
        PostgresPanelStore(db, PostgresEventLog(db, clock)), clock, state.panel_files
    )


Service = Annotated[PanelService, Depends(service)]


@router.get("/v1/bots/{bot_id}/sidebar", openapi_extra=_META)
async def bot_sidebar(
    bot_id: UUID, principal: BrowserPrincipal, found: Service, response: Response
) -> Sidebar:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await found.read(principal.tenant(), bot_id)
    except BotNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Bot unavailable", status_code=404) from None


@router.put("/v1/bots/{bot_id}/sidebar", openapi_extra=_META)
async def update_sidebar(
    bot_id: UUID, body: PanelUpdate, principal: BrowserPrincipal, found: Service
) -> PanelLayout:
    try:
        return await found.configure(principal.tenant(), bot_id, body)
    except BotNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Bot unavailable", status_code=404) from None
    except StaleLayout:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Panel layout changed", status_code=409
        ) from None
    except ValueError:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid sidebar", status_code=422) from None
