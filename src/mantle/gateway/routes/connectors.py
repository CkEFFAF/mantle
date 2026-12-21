"""Owner-only browser routes for HTTPS and device-local MCP connectors."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator

from mantle.auth.credential_cipher import CredentialCipher
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.permissions import ActionClass, Verdict
from mantle.core.protocol import Clock, IdSource
from mantle.fabric.connector_catalog import suggest_tool_policy
from mantle.fabric.connector_discovery import ConnectorDiscoveryTransport
from mantle.fabric.connector_http import PublicConnectorHttpTransport
from mantle.fabric.connector_stdio import DeviceConnectors
from mantle.fabric.connectors import (
    ConnectorCheck,
    ConnectorCheckFailed,
    ConnectorService,
    ToolReview,
)
from mantle.substrate.bot_connectors_protocol import (
    BotConnectorConflict,
    BotConnectorNotFound,
    InvalidBotConnector,
)
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.connectors_protocol import (
    MAX_TOOLS,
    MAX_WORKSPACES,
    TOOL_NAME,
    Connector,
    ConnectorAuth,
    ConnectorConflict,
    ConnectorCredentialUnavailable,
    ConnectorDraft,
    ConnectorNotFound,
    ConnectorPatch,
    ConnectorStatus,
    ConnectorTool,
    ConnectorToolChange,
    DeviceStdio,
    InvalidConnector,
    ToolPolicy,
)
from mantle.substrate.database import CONNECTION_ERRORS
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(
    prefix="/v1/connectors",
    tags=["connectors"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422, 502, 503)},
)
_META = {"x-mantle-idempotent": False}
_CACHE = {"Cache-Control": "private, no-store"}
_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
_Version = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
_Secret = Annotated[SecretStr, Field(min_length=1, max_length=8192)]
_Workspaces = Annotated[tuple[UUID, ...], Field(max_length=MAX_WORKSPACES)]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_unknown_fields(cls, data: object) -> object:
        if isinstance(data, dict) and data.keys() - cls.model_fields.keys():
            raise ValueError("Unsupported connector fields")
        return data


class _CreateBody(_Input):
    name: _Name
    url: Annotated[str, StringConstraints(min_length=1, max_length=3072)] | None = Field(
        default=None, repr=False
    )
    transport: Literal["http", "device_stdio"] = "http"
    device_id: UUID | None = None
    command_ref: (
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")] | None
    ) = None
    auth_kind: ConnectorAuth = "none"
    secret: _Secret | None = Field(default=None, repr=False)
    workspaces: _Workspaces = ()

    @model_validator(mode="after")
    def _one_endpoint(self) -> Self:
        if self.transport == "http":
            if self.url is None or self.device_id is not None or self.command_ref is not None:
                raise ValueError("Expected an HTTPS endpoint")
        elif (
            not self.device_id
            or not self.command_ref
            or self.url is not None
            or self.auth_kind != "none"
            or self.secret is not None
        ):
            raise ValueError("Expected only a device and local server reference")
        return self


class _VersionBody(_Input):
    version: _Version


class _PolicyBody(_Input):
    enabled: Annotated[bool, Field(strict=True)] = False
    action_class: ActionClass | None = None
    decision: Verdict | None = None

    @model_validator(mode="after")
    def _require_mapping(self) -> Self:
        if self.action_class is None and (self.enabled or self.decision is not None):
            raise ValueError("Connector tool policy requires an action class")
        return self


class _ToolReviewBody(_Input):
    name: Annotated[str, StringConstraints(pattern=TOOL_NAME)]
    input_schema_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    policy: _PolicyBody

    def review(self) -> ToolReview:
        return ToolReview(
            self.name,
            self.input_schema_hash,
            ToolPolicy(
                enabled=self.policy.enabled,
                action_class=self.policy.action_class,
                decision=self.policy.decision,
            ),
        )


class _PatchBody(_VersionBody):
    name: _Name | None = None
    workspaces: _Workspaces | None = None
    auth_kind: ConnectorAuth | None = None
    secret: _Secret | None = Field(default=None, repr=False)
    tool_reviews: tuple[_ToolReviewBody, ...] = Field(default=(), max_length=MAX_TOOLS)
    acknowledge_changes: Annotated[bool, Field(strict=True)] = False


class ConnectorReply(BaseModel):
    id: UUID
    name: str
    transport: Literal["http", "device_stdio"]
    url: str | None
    device_id: UUID | None
    command_ref: str | None
    auth_kind: ConnectorAuth
    tools: tuple[ConnectorTool, ...]
    tool_policy: dict[str, ToolPolicy]
    suggestions: dict[str, ToolPolicy]
    workspaces: tuple[UUID, ...]
    status: ConnectorStatus
    checked_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class ConnectorList(BaseModel):
    items: list[ConnectorReply]


def _reply(item: Connector) -> ConnectorReply:
    return ConnectorReply(
        id=item.id,
        name=item.name,
        transport=item.transport,
        url=item.url or None,
        device_id=item.stdio.device_id if item.stdio else None,
        command_ref=item.stdio.command_ref if item.stdio else None,
        auth_kind=item.auth_kind,
        tools=item.tools,
        tool_policy=item.tool_policy,
        suggestions={tool.name: suggest_tool_policy(tool) for tool in item.tools},
        workspaces=item.workspaces,
        status=item.status,
        checked_at=item.checked_at,
        version=item.version,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


async def _service(request: Request) -> ConnectorService:
    cipher: CredentialCipher | None = getattr(request.app.state, "credential_cipher", None)
    if cipher is None:
        raise _unavailable()
    database = await identity_database(request)
    clock: Clock = request.app.state.connector_clock
    ids: IdSource = request.app.state.connector_ids
    transport: ConnectorDiscoveryTransport = request.app.state.connector_transport
    events = PostgresEventLog(database, clock)
    return ConnectorService(
        PostgresConnectorStore(database, events, cipher, ids),
        transport,
        clock,
        devices=DeviceConnectors(
            getattr(request.app.state, "device_links", None),
            PostgresDeviceRegistry(database, events),
            ids,
        ),
        list_workspaces=PostgresWorkspaceStore(database).list_workspaces,
    )


_Service = Annotated[ConnectorService, Depends(_service)]


def _unavailable() -> MantleError:
    return MantleError(
        ErrorCode.SERVICE_UNAVAILABLE,
        "Connector storage unavailable",
        status_code=503,
        headers=_CACHE,
    )


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers.update(_CACHE)
    try:
        yield
    except (ConnectorNotFound, BotConnectorNotFound):
        raise MantleError(
            ErrorCode.NOT_FOUND, "Connector resource unavailable", status_code=404, headers=_CACHE
        ) from None
    except ConnectorConflict as error:
        if error.current is None:
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "Connector state conflict",
                status_code=409,
                headers=_CACHE,
            ) from None
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "Connector changed",
            status_code=409,
            details={"current_version": error.current},
            headers=_CACHE,
        ) from None
    except BotConnectorConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "Connector binding changed",
            status_code=409,
            headers=_CACHE,
        ) from None
    except (InvalidConnector, InvalidBotConnector):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Invalid connector request",
            status_code=422,
            headers=_CACHE,
        ) from None
    except ConnectorCheckFailed as error:
        code, status = (
            (ErrorCode.VALIDATION_FAILED, 422)
            if error.status == "auth_required"
            else (ErrorCode.PROVIDER_UNAVAILABLE, 502)
        )
        raise MantleError(
            code,
            "Connector discovery failed",
            status_code=status,
            details={"status": error.status},
            headers=_CACHE,
        ) from None
    except (ConnectorCredentialUnavailable, *CONNECTION_ERRORS):
        raise _unavailable() from None


@router.get("", openapi_extra=_META)
async def list_connectors(
    response: Response, principal: BrowserPrincipal, service: _Service
) -> ConnectorList:
    with _errors(response):
        return ConnectorList(
            items=[_reply(item) for item in await service.list_connectors(principal.tenant())]
        )


@router.post("", status_code=201, openapi_extra=_META)
async def create_connector(
    body: _CreateBody,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> ConnectorReply:
    ids: IdSource = request.app.state.connector_ids
    draft = ConnectorDraft(
        id=ids(),
        name=body.name,
        url=body.url or "",
        stdio=DeviceStdio(body.device_id, body.command_ref)
        if body.device_id and body.command_ref
        else None,
        auth_kind=body.auth_kind,
        secret=body.secret,
        workspaces=body.workspaces,
    )
    with _errors(response):
        return _reply(await service.create(principal.tenant(), draft))


@router.get("/{connector_id}", openapi_extra=_META)
async def get_connector(
    connector_id: UUID, response: Response, principal: BrowserPrincipal, service: _Service
) -> ConnectorReply:
    with _errors(response):
        return _reply(await service.get(principal.tenant(), connector_id))


@router.patch("/{connector_id}", openapi_extra=_META)
async def update_connector(
    connector_id: UUID,
    body: _PatchBody,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> ConnectorReply:
    patch = ConnectorPatch(
        name=body.name,
        workspaces=body.workspaces,
        auth_kind=body.auth_kind,
        secret=body.secret,
        acknowledge_changes=body.acknowledge_changes,
    )
    with _errors(response):
        return _reply(
            await service.update(
                principal.tenant(),
                connector_id,
                patch,
                tuple(review.review() for review in body.tool_reviews),
                if_version=body.version,
            )
        )


@router.delete("/{connector_id}", status_code=204, openapi_extra=_META)
async def delete_connector(
    connector_id: UUID,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> None:
    with _errors(response):
        await service.delete(principal.tenant(), connector_id, if_version=version)


@router.post("/{connector_id}/refresh", openapi_extra=_META)
async def refresh_connector(
    connector_id: UUID,
    body: _VersionBody,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> ConnectorReply:
    with _errors(response):
        return _reply(
            await service.refresh(principal.tenant(), connector_id, if_version=body.version)
        )


@router.post("/{connector_id}/test", openapi_extra=_META)
async def test_connector(
    connector_id: UUID,
    body: _VersionBody,
    response: Response,
    principal: BrowserPrincipal,
    service: _Service,
) -> ConnectorCheck:
    with _errors(response):
        return await service.test(principal.tenant(), connector_id, if_version=body.version)


@router.get("/{connector_id}/changes", openapi_extra=_META)
async def connector_changes(
    connector_id: UUID, response: Response, principal: BrowserPrincipal, service: _Service
) -> list[ConnectorToolChange]:
    with _errors(response):
        return await service.changes(principal.tenant(), connector_id)


def configure(
    app: FastAPI,
    clock: Clock,
    ids: IdSource,
    *,
    transport: ConnectorDiscoveryTransport | None = None,
) -> None:
    app.state.connector_clock = clock
    app.state.connector_ids = ids
    app.state.connector_transport = (
        transport if transport is not None else PublicConnectorHttpTransport()
    )
    app.include_router(router)
