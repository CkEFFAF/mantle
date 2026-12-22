"""Device owner invitations and recipient grant lifecycle routes."""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.settings import Settings
from mantle.fabric.sharing import (
    DeviceSharing,
    InvitationDraft,
    Preset,
    invalid_share,
    permissions,
    unavailable_share,
)
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.shares import PostgresSharingStore
from mantle.substrate.shares_protocol import (
    AmbiguousConfirmation,
    GrantChanges,
    GrantStatus,
    SharedGrant,
)

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1", tags=["device sharing"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "Browser permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Device invitation or grant unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid sharing request"},
    503: {"model": ErrorEnvelope, "description": "Device sharing unavailable"},
}
_CONFLICT = {
    "model": ErrorEnvelope,
    "description": "Device sharing request is ambiguous or in progress",
}
_WRITE = {"x-mantle-idempotent": False}
_RECENT = {**_WRITE, "x-mantle-step-up": True}


class InviteDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permissions: JsonObject | Preset = "view"
    access_ends_at: AwareDatetime | None = None
    code_ttl_hours: int = Field(default=24, strict=True, ge=1, le=168)
    max_uses: int = Field(default=1, strict=True, ge=1, le=32)
    requires_confirmation: bool = Field(default=True, strict=True)


class InvitationReply(BaseModel):
    id: UUID
    code: str | None
    link: str | None
    expires_at: datetime
    secret_shown: bool = False


class RedeemInvitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: SecretStr = Field(max_length=128)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool = Field(strict=True)
    grantee_id: UUID | None = None


class EditGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permissions: JsonObject | None = None
    ends_at: AwareDatetime | None = None
    grace_seconds: int | None = Field(default=None, strict=True, ge=0, le=3600)


class GrantReply(BaseModel):
    id: UUID
    device_id: UUID
    invitation_id: UUID
    owner_id: UUID
    grantee_id: UUID
    grantee_name: str | None = None
    permissions: JsonObject
    status: GrantStatus
    starts_at: datetime | None
    ends_at: datetime | None
    revoked_at: datetime | None
    grace_seconds: int


def _reply(grant: SharedGrant, clock: Clock) -> GrantReply:
    return GrantReply(**asdict(grant), status=grant.status(clock.now()))


def _clock(request: Request) -> Clock:
    clock: Clock = request.app.state.device_clock
    return clock


async def sharing_store(request: Request) -> PostgresSharingStore:
    db = await identity_database(request)
    return PostgresSharingStore(db, PostgresEventLog(db, _clock(request)))


ShareStoreDependency = Annotated[PostgresSharingStore, Depends(sharing_store)]


async def sharing_service(request: Request, store: ShareStoreDependency) -> DeviceSharing:
    db = await identity_database(request)
    config: Settings = request.app.state.device_settings
    ids: IdSource = request.app.state.device_ids
    clock = _clock(request)
    return DeviceSharing(
        store,
        PostgresDeviceRegistry(db, PostgresEventLog(db, clock)),
        clock,
        ids,
        config.public_url,
    )


SharingDependency = Annotated[DeviceSharing, Depends(sharing_service)]


@router.post(
    "/devices/{device_id}/invitations",
    status_code=201,
    response_model=InvitationReply,
    responses={**_ERRORS, 409: _CONFLICT},
    openapi_extra={**_RECENT, "x-mantle-idempotent": True},
)
async def invite_device(
    device_id: UUID,
    body: InviteDevice,
    principal: RecentPrincipal,
    service: SharingDependency,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    draft = InvitationDraft(
        body.permissions,
        body.access_ends_at,
        body.code_ttl_hours,
        body.max_uses,
        body.requires_confirmation,
    )

    async def create(work: UnitOfWork | None) -> WriteResponse:
        issued = await service.invite(tenant, device_id, draft, work=work)
        return WriteResponse(201, InvitationReply(**asdict(issued)).model_dump(mode="json"))

    response = await idem.execute(
        tenant, body.model_dump(mode="json"), create, secret_fields=frozenset({"code", "link"})
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post(
    "/invitations/redeem",
    status_code=202,
    openapi_extra=_WRITE,
    responses={
        **_ERRORS,
        429: {
            "model": ErrorEnvelope,
            "description": "Hourly unsuccessful claim limit reached",
            "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
        },
    },
)
async def redeem_invitation(
    body: RedeemInvitation,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    service: SharingDependency,
) -> GrantReply:
    grant = await service.redeem(principal.tenant(), body.code.get_secret_value())
    response.headers["Cache-Control"] = "no-store"
    return _reply(grant, _clock(request))


@router.post(
    "/invitations/{invitation_id}/confirm",
    status_code=204,
    openapi_extra=_WRITE,
    responses={**_ERRORS, 409: _CONFLICT},
)
async def confirm_invitation(
    invitation_id: UUID,
    body: Confirmation,
    request: Request,
    principal: BrowserPrincipal,
    store: ShareStoreDependency,
) -> Response:
    try:
        result = await store.confirm(
            principal.tenant(), invitation_id, body.grantee_id, body.approve, _clock(request).now()
        )
    except AmbiguousConfirmation:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Choose a recipient to confirm", status_code=409
        ) from None
    if result is None:
        raise unavailable_share()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/devices/{device_id}/grants", responses=_ERRORS)
async def list_grants(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: ShareStoreDependency,
) -> list[GrantReply]:
    tenant = principal.tenant()
    grants = await store.grants(tenant, device_id)
    if not grants:
        db = await identity_database(request)
        registry = PostgresDeviceRegistry(db, PostgresEventLog(db, _clock(request)))
        if await registry.get(tenant, device_id) is None:
            raise unavailable_share()
    response.headers["Cache-Control"] = "no-store"
    names = await store.grantee_names(tenant, device_id) if grants else {}
    return [
        _reply(grant, _clock(request)).model_copy(
            update={"grantee_name": names.get(grant.grantee_id)}
        )
        for grant in grants
    ]


@router.patch("/grants/{grant_id}", openapi_extra=_RECENT, responses=_ERRORS)
async def edit_grant(
    grant_id: UUID,
    body: EditGrant,
    request: Request,
    response: Response,
    principal: RecentPrincipal,
    store: ShareStoreDependency,
) -> GrantReply:
    if not body.model_fields_set:
        raise invalid_share("Provide new grant settings")
    clock = _clock(request)
    now = clock.now()
    if body.ends_at is not None and body.ends_at <= now:
        raise invalid_share("Device access must end in the future")
    changes = GrantChanges(
        permissions(body.permissions) if body.permissions is not None else None,
        body.ends_at,
        "ends_at" in body.model_fields_set,
        body.grace_seconds,
    )
    grant = await store.change(principal.tenant(), grant_id, changes, now)
    if grant is None:
        raise unavailable_share()
    response.headers["Cache-Control"] = "no-store"
    return _reply(grant, clock)


@router.post("/grants/{grant_id}/revoke", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def revoke_grant(
    grant_id: UUID,
    request: Request,
    principal: BrowserPrincipal,
    store: ShareStoreDependency,
) -> Response:
    if await store.revoke(principal.tenant(), grant_id, _clock(request).now()) is None:
        raise unavailable_share()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def install(app: FastAPI) -> None:
    app.include_router(router)
