"""The experiment SDK on one device: give it access with one press, and take it back (m32 §4.18)."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from mantle.auth.tokens import TokenService
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Grant, Principal
from mantle.core.protocol import Clock, IdSource
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.auth_protocol import TokenListing
from mantle.substrate.devices import PostgresDeviceRegistry

from ..authentication import BrowserPrincipal, RecentPrincipal, TokenDependency
from ..device_tokens import device_tokens, token_name
from .devices import _READ_ERRORS, RegistryDependency, _get_device, _missing_device

_LOG = logging.getLogger("mantle.device_sdk")
SDK_FEATURE = "client.sdk.v1"
_LIFETIME = timedelta(days=365)
_ASK_S = 40
Access = Literal["experiments", "full"]
# "full" is everything a token can be granted on what the owner holds. What asks for a browser
# session (security settings, new tokens, confirming a bot's drafts) stays with the owner.
_OPS: dict[Access, tuple[str, ...]] = {
    "experiments": (
        GrantOperation.EXPERIMENTS_READ.value,
        GrantOperation.EXPERIMENTS_WRITE.value,
    ),
    "full": tuple(op.value for op in GrantOperation),
}

router = APIRouter(prefix="/v1/devices", tags=["devices"])
_ERRORS: dict[int | str, dict[str, object]] = {
    **_READ_ERRORS,
    409: {"model": ErrorEnvelope, "description": "The device cannot do this now"},
}


class SdkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access: Access = "experiments"


class SdkReply(BaseModel):
    """``device`` is what stands in the way of asking the device, ``problem`` what it found."""

    on: bool
    access: Access | None = None
    own: bool = False
    device: Literal["ready", "offline", "old", "silent"]
    problem: Literal["missing", "refused", "unreachable"] | None = None
    expires_at: datetime | None = None
    last_used_at: datetime | None = None


class _Said(BaseModel):
    model_config = ConfigDict(extra="ignore")
    own: bool
    stored: bool
    problem: Literal["missing", "refused", "unreachable"] | None = None


class _Device:
    """One device of the signed-in owner, and the way to ask it."""

    def __init__(self, request: Request, principal: Principal, device_id: UUID) -> None:
        self._links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
        self._ids: IdSource = request.app.state.device_ids
        self._owner, self._id = principal.tenant().user_id, device_id

    def reach(self) -> Literal["ready", "offline", "old"]:
        features = self._links.online(self._owner, self._id) if self._links else None
        return "offline" if features is None else "ready" if SDK_FEATURE in features else "old"

    async def ask(self, args: dict[str, JsonValue]) -> _Said | None:
        if self._links is None or self.reach() != "ready":
            return None
        try:
            reply = await self._links.invoke(
                self._owner, self._id, "client.sdk", args, run_id=self._ids(), timeout_s=_ASK_S
            )
            return _Said.model_validate(reply.data) if reply.ok else None
        except (DeviceUnavailable, TimeoutError, ValidationError):
            return None


async def _checked(
    request: Request, store: PostgresDeviceRegistry, principal: Principal, device_id: UUID
) -> tuple[str, _Device]:
    row = await _get_device(store, principal, device_id)
    if row.revoked_at is not None:
        raise _missing_device()
    return row.name, _Device(request, principal, device_id)


def _reply(tokens: list[TokenListing], device: _Device, said: _Said | None) -> SdkReply:
    reach = device.reach()
    reply = SdkReply(on=bool(tokens), device="silent" if reach == "ready" and not said else reach)
    if tokens:
        reply.expires_at = tokens[0].info.expires_at
        reply.last_used_at = tokens[0].info.last_used_at
        # The least any of them can do: a wider one is not reported before it is the only one.
        full = all(set(_OPS["full"]) <= {o for g in t.grants for o in g.ops} for t in tokens)
        reply.access = "full" if full else "experiments"
    if said:
        reply.own = said.own
        # The device lost what it was given, for example after it was enrolled again.
        lost = reply.on and not said.stored and not said.own
        reply.problem = "refused" if lost else said.problem if reply.on or said.own else None
    return reply


@router.get("/{device_id}/sdk", responses=_ERRORS)
async def device_sdk(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    service: TokenDependency,
) -> SdkReply:
    """Whether the SDK on this device has access, and whether it reaches the server from there."""
    response.headers["Cache-Control"] = "no-store"
    _, device = await _checked(request, store, principal, device_id)
    clock: Clock = request.app.state.device_clock
    said, tokens = await asyncio.gather(
        device.ask({}), device_tokens(service, principal, device_id, clock.now())
    )
    return _reply(tokens, device, said)


@router.post(
    "/{device_id}/sdk",
    openapi_extra={"x-mantle-step-up": True, "x-mantle-idempotent": False},
    responses=_ERRORS,
)
async def enable_device_sdk(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: RecentPrincipal,
    store: RegistryDependency,
    service: TokenDependency,
    body: SdkRequest | None = None,
) -> SdkReply:
    """Make a token and hand it to the device. It replaces the last one.

    It reaches experiments only, unless the owner asks for everything a token can be granted.
    """
    response.headers["Cache-Control"] = "no-store"
    access = body.access if body else "experiments"
    return await turn_on(request, principal, store, service, device_id, access)


async def turn_on(
    request: Request,
    principal: Principal,
    store: PostgresDeviceRegistry,
    service: TokenService,
    device_id: UUID,
    access: Access = "experiments",
) -> SdkReply:
    """The caller has checked that the owner verified who they are a short time ago."""
    name, device = await _checked(request, store, principal, device_id)
    if (reach := device.reach()) != "ready":
        text = "The device is offline" if reach == "offline" else "Update this client first"
        raise MantleError(
            ErrorCode.STATE_CONFLICT, text, status_code=409, details={"reason": reach}
        )
    clock: Clock = request.app.state.device_clock
    before = await device_tokens(service, principal, device_id, clock.now())
    issued = await service.create(
        principal,
        token_name(name, device_id),
        clock.now() + _LIFETIME,
        (Grant(f"user:{principal.user_id}/**", _OPS[access], "never"),),
    )
    said: _Said | None = None
    try:
        said = await device.ask({"token": issued.token})
    finally:
        # Also when this request is cut short: a token nobody holds must not stay valid.
        if said is None or not said.stored:
            await asyncio.shield(service.revoke(principal, issued.info.id))
    if said is None or not said.stored:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "The device did not answer", status_code=503
        )
    for old in before:
        await service.revoke(principal, old.info.id)
    _LOG.info("SDK turned on for device %s with access %s", device_id, access)
    tokens = await device_tokens(service, principal, device_id, clock.now())
    return _reply(tokens, device, said)


@router.delete("/{device_id}/sdk", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def disable_device_sdk(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    service: TokenDependency,
) -> SdkReply:
    """Take the access back. This works while the device is offline: the token stops at once."""
    response.headers["Cache-Control"] = "no-store"
    _, device = await _checked(request, store, principal, device_id)
    clock: Clock = request.app.state.device_clock
    for item in await device_tokens(service, principal, device_id, clock.now()):
        await service.revoke(principal, item.info.id)
    return _reply([], device, await device.ask({"token": None}))
