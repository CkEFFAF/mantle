"""The client program on one device: its version, automatic updates and updating it now."""

from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.principal import Principal
from mantle.fabric.links import DeviceUnavailable
from mantle.substrate.devices import PostgresDeviceRegistry

from ..authentication import BrowserPrincipal
from ..client_updates import ClientStatus, ClientUpdates, FailedUpdate, UpdateRefused
from .devices import (
    _READ_ERRORS,
    RegistryDependency,
    _client_version,
    _get_device,
    _missing_device,
)

router = APIRouter(prefix="/v1/devices", tags=["devices"])
_ERRORS: dict[int | str, dict[str, object]] = {
    **_READ_ERRORS,
    409: {"model": ErrorEnvelope, "description": "The device cannot do this now"},
}


class ClientReply(BaseModel):
    """The client on one device. ``state`` is about the newest version this server has."""

    version: str
    latest: str | None = None
    state: Literal["current", "available", "waiting", "manual", "offline"]
    auto: bool | None = None
    failed: FailedUpdate | None = None


class ClientEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto: bool


async def _client(
    request: Request,
    principal: Principal,
    store: PostgresDeviceRegistry,
    device_id: UUID,
    ask: Callable[[ClientUpdates, UUID], Awaitable[ClientStatus]] | None = None,
) -> ClientReply:
    tenant = principal.tenant()
    device = await _get_device(store, principal, device_id)
    if device.revoked_at is not None:
        raise _missing_device()
    updates: ClientUpdates | None = getattr(request.app.state, "client_updates", None)
    latest = updates.release.version if updates and updates.release else None
    reply = ClientReply(version=_client_version(device), latest=latest, state="offline")
    owner = tenant.user_id
    features = updates.links.online(owner, device_id) if updates else None
    if updates is None or features is None:
        if ask is not None:
            raise MantleError(ErrorCode.STATE_CONFLICT, "The device is offline", status_code=409)
        return reply
    if not updates.able(owner, device_id):
        if ask is not None:
            raise MantleError(
                ErrorCode.STATE_CONFLICT, "Update this client by hand once", status_code=409
            )
        reply.state = "manual" if updates.newer(reply.version) else "current"
        return reply
    try:
        seen = await (ask(updates, owner) if ask else updates.status(owner, device_id))
    except UpdateRefused:
        seen = await _again(updates, owner, device_id)
    except (DeviceUnavailable, TimeoutError):
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "The device did not answer", status_code=503
        ) from None
    reply.version, reply.auto = seen.version, seen.auto
    reply.failed = seen.failed if seen.failed and updates.newer(seen.version) else None
    reply.state = (
        "waiting" if seen.waiting else "available" if updates.newer(seen.version) else "current"
    )
    return reply


async def _again(updates: ClientUpdates, owner: UUID, device_id: UUID) -> ClientStatus:
    """The device refused; its status says why."""
    try:
        return await updates.status(owner, device_id)
    except (DeviceUnavailable, TimeoutError, UpdateRefused):
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "The device did not answer", status_code=503
        ) from None


@router.get("/{device_id}/client", responses=_ERRORS)
async def device_client(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
) -> ClientReply:
    """The version a device runs, whether a newer one is ready, and why the last one failed."""
    response.headers["Cache-Control"] = "no-store"
    return await _client(request, principal, store, device_id)


@router.patch(
    "/{device_id}/client", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS
)
async def edit_device_client(
    device_id: UUID,
    body: ClientEdit,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
) -> ClientReply:
    """Turn automatic updates of one device on or off. The device itself keeps the choice."""
    response.headers["Cache-Control"] = "no-store"
    return await _client(
        request,
        principal,
        store,
        device_id,
        lambda updates, owner: updates.status(owner, device_id, auto=body.auto),
    )


@router.post(
    "/{device_id}/client/update",
    openapi_extra={"x-mantle-idempotent": False},
    responses=_ERRORS,
)
async def update_device_client(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
) -> ClientReply:
    """Send the newest client now, even after it failed or with automatic updates off."""
    response.headers["Cache-Control"] = "no-store"
    return await _client(
        request,
        principal,
        store,
        device_id,
        lambda updates, owner: updates.send(owner, device_id, asked=True),
    )
