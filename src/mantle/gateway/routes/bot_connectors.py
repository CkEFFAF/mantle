"""Browser-only per-Bot MCP grants. No secrets, endpoints or invocation API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, StringConstraints

from mantle.core.protocol import Clock, IdSource
from mantle.fabric.bot_connectors import BotConnectorService
from mantle.substrate.bot_connectors import PostgresBotConnectorStore
from mantle.substrate.bot_connectors_protocol import BotConnectorGrant
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.connectors_protocol import MAX_TOOLS, TOOL_NAME
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import BrowserPrincipal, identity_database
from .connectors import _META, _errors, _Input, _unavailable, _Version

router = APIRouter(prefix="/v1/bots/{bot_id}/connectors", tags=["connectors"])


class BotConnectorSelection(_Input):
    connector_version: _Version
    if_grant_id: UUID | None = None
    # No default: omission must not grant access to all enabled tools.
    tools: tuple[Annotated[str, StringConstraints(pattern=TOOL_NAME)], ...] = Field(
        max_length=MAX_TOOLS
    )


async def _service(request: Request) -> BotConnectorService:
    cipher = getattr(request.app.state, "credential_cipher", None)
    if cipher is None:
        raise _unavailable()
    database = await identity_database(request)
    clock: Clock = request.app.state.connector_clock
    ids: IdSource = request.app.state.connector_ids
    events = PostgresEventLog(database, clock)
    return BotConnectorService(
        PostgresBotConnectorStore(database, events),
        PostgresBotStore(database, events),
        PostgresConnectorStore(database, events, cipher, ids),
        PostgresWorkspaceStore(database),
        ids,
    )


async def configured_service(request: Request) -> BotConnectorService | None:
    if getattr(request.app.state, "credential_cipher", None) is None:
        return None
    return await _service(request)


_Service = Annotated[BotConnectorService, Depends(_service)]


@router.get("", openapi_extra=_META)
async def list_bot_connectors(
    bot_id: UUID,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> list[BotConnectorGrant]:
    with _errors(response):
        return await service.list_grants(principal.tenant(), bot_id)


@router.put("/{connector_id}", openapi_extra=_META)
async def set_bot_connector(
    bot_id: UUID,
    connector_id: UUID,
    body: BotConnectorSelection,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> BotConnectorGrant:
    with _errors(response):
        return await service.bind(
            principal.tenant(),
            bot_id,
            connector_id,
            connector_version=body.connector_version,
            tools=body.tools,
            if_grant_id=body.if_grant_id,
        )


@router.delete("/{connector_id}", status_code=204, openapi_extra=_META)
async def revoke_bot_connector(
    bot_id: UUID,
    connector_id: UUID,
    if_grant_id: UUID,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> None:
    with _errors(response):
        await service.revoke(principal.tenant(), bot_id, connector_id, if_grant_id=if_grant_id)
