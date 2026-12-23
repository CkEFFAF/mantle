"""HTTP entry points for creating and redeeming device enrollment tokens."""

import re
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, StringConstraints

from mantle.core.device_pki import DeviceAuthority
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.settings import Settings
from mantle.fabric.enrollment import DeviceEnrollmentRequest, EnrollmentService
from mantle.fabric.links import DeviceLinks
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.devices_protocol import CapabilityAd, Device, DeviceStatus, EnrollmentHints
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.shares_protocol import SharedDevice

from ..authentication import (
    BrowserPrincipal,
    RecentPrincipal,
    TokenDependency,
    identity_database,
    require_grant,
)
from ..device_links import refresh_after_revocation
from ..device_tokens import device_tokens
from ..idempotency import IdempotentRequest, WriteResponse
from .sharing import ShareStoreDependency

router = APIRouter(prefix="/v1/devices", tags=["devices"])
_WRITE = {"x-mantle-idempotent": True}
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorEnvelope, "description": "Invalid request body"},
    409: {"model": ErrorEnvelope, "description": "Idempotent request in progress"},
    422: {"model": ErrorEnvelope, "description": "Invalid enrollment request"},
    503: {"model": ErrorEnvelope, "description": "Device enrollment unavailable"},
}
_READ_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Device access denied"},
    404: {"model": ErrorEnvelope, "description": "Device unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid device or paging parameters"},
    503: {"model": ErrorEnvelope, "description": "Device storage unavailable"},
}
_READ = {"x-mantle-grant": GrantOperation.DEVICES_READ.value}
DeviceReader = Annotated[Principal, Depends(require_grant(GrantOperation.DEVICES_READ))]
PageSize = Annotated[int, Query(ge=1, le=100)]


class CreateEnrollmentToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    labels: tuple[Annotated[str, StringConstraints(min_length=1, max_length=64)], ...] = Field(
        default=(), max_length=32
    )
    projects: tuple[UUID, ...] = Field(default=(), max_length=32)
    ttl_minutes: Annotated[int, Field(strict=True, ge=15, le=1440)] = 15


class EnrollDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr = Field(max_length=128)
    via: UUID | None = None
    public_key: str = Field(min_length=44, max_length=44)
    csr: SecretStr = Field(min_length=1, max_length=8192)
    inventory: JsonObject = Field(max_length=9)
    excluded: tuple[str, ...] = Field(default=(), max_length=9)
    client_version: str = Field(max_length=64, pattern=r"^[0-9A-Za-z][0-9A-Za-z_.+\-]*$")
    protocol_versions: tuple[Annotated[int, Field(strict=True, ge=1, le=255)], ...] = Field(
        min_length=1, max_length=16
    )
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None


class EnrollmentTokenReply(BaseModel):
    id: UUID
    token: str | None
    expires_at: datetime
    commands: dict[str, str] | None
    qr_payload: str | None
    link: str | None
    secret_shown: bool = False


class EnrollmentReply(BaseModel):
    device_id: UUID
    certificate_pem: str
    ca_pem: str
    device_endpoint: str


class DeviceReply(BaseModel):
    id: UUID
    name: str
    labels: tuple[str, ...]
    projects: tuple[UUID, ...]
    status: DeviceStatus
    last_seen_at: datetime | None
    revoked_at: datetime | None
    enrolled_at: datetime
    certificate_expires_at: datetime
    client_version: str
    protocol_version: int


class SharedDeviceReply(BaseModel):
    id: UUID
    name: str
    status: DeviceStatus
    shared_by: UUID
    permissions: JsonObject


class DevicePage(BaseModel):
    items: list[DeviceReply | SharedDeviceReply]
    next_cursor: UUID | None


class DeviceInventoryReply(BaseModel):
    data: JsonObject
    hash: str
    excluded: tuple[str, ...]
    updated_at: datetime


class DeviceEventReply(BaseModel):
    id: int
    ts: datetime
    type: str
    trust: Literal["trusted", "internal", "untrusted"] = "untrusted"
    provenance: JsonObject = Field(default_factory=dict)


class DeviceEventPage(BaseModel):
    items: list[DeviceEventReply]
    next_cursor: int | None


class EditDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    labels: tuple[Annotated[str, StringConstraints(min_length=1, max_length=64)], ...] | None = (
        Field(default=None, max_length=32)
    )


async def registry(request: Request) -> PostgresDeviceRegistry:
    db = await identity_database(request)
    clock: Clock = request.app.state.device_clock
    return PostgresDeviceRegistry(db, PostgresEventLog(db, clock))


RegistryDependency = Annotated[PostgresDeviceRegistry, Depends(registry)]


def _online_status(
    request: Request, status: DeviceStatus, last_seen: datetime | None
) -> DeviceStatus:
    clock: Clock = request.app.state.device_clock
    config: Settings = request.app.state.device_settings
    if (
        status == "online"
        and last_seen is not None
        and clock.now() < last_seen + timedelta(seconds=config.device_heartbeat_s * 3)
    ):
        return "online"
    return "offline"


def _client_version(device: Device) -> str:
    """The running client's version; the registration keeps the one that enrolled the device."""
    system = device.inventory.get("system")
    running = system.get("client_version") if isinstance(system, dict) else None
    if isinstance(running, str) and re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_.+\-]{0,63}", running):
        return running
    return device.client_version


def _summary(device: Device | SharedDevice, request: Request) -> DeviceReply | SharedDeviceReply:
    status = _online_status(request, device.status, device.last_seen_at)
    if isinstance(device, SharedDevice):
        return SharedDeviceReply(
            id=device.id,
            name=device.name,
            status=status,
            shared_by=device.owner_id,
            permissions=device.permissions,
        )
    return DeviceReply(
        id=device.id,
        name=device.name,
        labels=device.labels,
        projects=device.projects,
        status=status if device.revoked_at is None else "offline",
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        enrolled_at=device.enrolled_at,
        certificate_expires_at=device.cert_expires_at,
        client_version=_client_version(device),
        protocol_version=device.protocol_version,
    )


def _missing_device() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)


async def _get_device(
    store: PostgresDeviceRegistry, principal: Principal, device_id: UUID
) -> Device:
    device = await store.get(principal.tenant(), device_id)
    if device is None:
        raise _missing_device()
    return device


@router.get("", openapi_extra=_READ, responses=_READ_ERRORS)
async def list_devices(
    request: Request,
    response: Response,
    principal: DeviceReader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    limit: PageSize = 50,
    cursor: UUID | None = None,
) -> DevicePage:
    tenant = principal.tenant()
    clock: Clock = request.app.state.device_clock
    own = await store.list_devices(tenant, limit=limit + 1, before=cursor)
    shared = await shares.shared_devices(tenant, clock.now(), limit=limit + 1, before=cursor)
    rows: list[Device | SharedDevice] = [*own, *shared]
    rows.sort(key=lambda row: row.id, reverse=True)
    response.headers["Cache-Control"] = "no-store"
    return DevicePage(
        items=[_summary(row, request) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


@router.get("/{device_id}", openapi_extra=_READ, responses=_READ_ERRORS)
async def get_device(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: DeviceReader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> DeviceReply | SharedDeviceReply:
    tenant = principal.tenant()
    clock: Clock = request.app.state.device_clock
    device = await store.get(tenant, device_id)
    response.headers["Cache-Control"] = "no-store"
    if device is not None:
        return _summary(device, request)
    shared = await shares.shared_devices(tenant, clock.now(), device_id=device_id, limit=1)
    if not shared:
        raise _missing_device()
    return _summary(shared[0], request)


@router.get("/{device_id}/inventory", openapi_extra=_READ, responses=_READ_ERRORS)
async def inventory(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: DeviceReader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> DeviceInventoryReply:
    tenant = principal.tenant()
    clock: Clock = request.app.state.device_clock
    device = await store.get(tenant, device_id)
    response.headers["Cache-Control"] = "no-store"
    if device is None:
        shared = await shares.shared_devices(tenant, clock.now(), device_id=device_id, limit=1)
        if not shared:
            raise _missing_device()
        candidate = shared[0]
        if (
            candidate.inventory is None
            or candidate.inventory_hash is None
            or candidate.excluded is None
            or candidate.last_inventory_at is None
        ):
            raise _missing_device()
        return DeviceInventoryReply(
            data=candidate.inventory,
            hash=candidate.inventory_hash.hex(),
            excluded=candidate.excluded,
            updated_at=candidate.last_inventory_at,
        )
    return DeviceInventoryReply(
        data=device.inventory,
        hash=device.inventory_hash.hex(),
        excluded=device.excluded,
        updated_at=device.last_inventory_at,
    )


@router.get("/{device_id}/capabilities", openapi_extra=_READ, responses=_READ_ERRORS)
async def capabilities(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: DeviceReader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> list[CapabilityAd]:
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if await store.get(tenant, device_id) is not None:
        return await store.list_ads(tenant, device_id)
    clock: Clock = request.app.state.device_clock
    now = clock.now()
    if not await shares.shared_devices(tenant, now, device_id=device_id, limit=1):
        raise _missing_device()
    return await shares.shared_capabilities(tenant, device_id, now)


@router.get("/{device_id}/events", openapi_extra=_READ, responses=_READ_ERRORS)
async def device_events(
    device_id: UUID,
    response: Response,
    principal: DeviceReader,
    store: RegistryDependency,
    limit: PageSize = 50,
    after: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> DeviceEventPage:
    await _get_device(store, principal, device_id)
    rows = await store.list_device_events(
        principal.tenant(), device_id, after=after, limit=limit + 1
    )
    response.headers["Cache-Control"] = "no-store"
    return DeviceEventPage(
        items=[
            DeviceEventReply(
                id=row.id,
                ts=row.ts,
                type=row.type,
                trust=row.trust,
                provenance=dict(row.provenance),
            )
            for row in rows[:limit]
        ],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


@router.patch("/{device_id}", openapi_extra={"x-mantle-idempotent": False}, responses=_READ_ERRORS)
async def edit_device(
    device_id: UUID,
    body: EditDevice,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> DeviceReply | SharedDeviceReply:
    if body.name is None and body.labels is None:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Provide a device name or labels", status_code=422
        )
    tenant = principal.tenant()
    row = await store.update_device(tenant, device_id, name=body.name, labels=body.labels)
    response.headers["Cache-Control"] = "no-store"
    if row is not None:
        return _summary(row, request)
    clock: Clock = request.app.state.device_clock
    now = clock.now()
    if not await shares.edit_shared(tenant, device_id, now, name=body.name, labels=body.labels):
        raise _missing_device()
    shared = await shares.shared_devices(tenant, now, device_id=device_id, limit=1)
    if not shared:
        raise _missing_device()
    return _summary(shared[0], request)


async def enrollment_service(request: Request) -> EnrollmentService:
    state = request.app.state
    authority: DeviceAuthority | None = state.device_authority
    config: Settings = state.device_settings
    if authority is None or config.public_url is None or config.device_endpoint is None:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE,
            "Device enrollment is unavailable",
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    db = await identity_database(request)
    clock: Clock = state.device_clock
    ids: IdSource = state.device_ids
    return EnrollmentService(
        PostgresDeviceRegistry(db, PostgresEventLog(db, clock)),
        authority,
        clock,
        ids,
        public_url=config.public_url,
        device_endpoint=config.device_endpoint,
    )


EnrollmentDependency = Annotated[EnrollmentService, Depends(enrollment_service)]


@router.post(
    "/enrollment-tokens",
    status_code=201,
    response_model=EnrollmentTokenReply,
    openapi_extra={**_WRITE, "x-mantle-step-up": True},
    responses={
        **_ERRORS,
        401: {
            "model": ErrorEnvelope,
            "description": "Browser session or recent confirmation required",
        },
        403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    },
)
async def create_enrollment_token(
    body: CreateEnrollmentToken,
    principal: RecentPrincipal,
    service: EnrollmentDependency,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    hints = EnrollmentHints(body.name, body.labels, body.projects)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        issued = await service.issue(tenant, hints, body.ttl_minutes, work=work)
        reply = EnrollmentTokenReply(**asdict(issued), qr_payload=issued.link)
        return WriteResponse(201, reply.model_dump(mode="json"))

    response = await idem.execute(
        tenant,
        body.model_dump(mode="json"),
        create,
        secret_fields=frozenset({"token", "link", "qr_payload", "commands"}),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post(
    "/enroll",
    status_code=201,
    response_model=EnrollmentReply,
    openapi_extra={**_WRITE, "x-mantle-public": True},
    responses={**_ERRORS, 404: {"model": ErrorEnvelope, "description": "Enrollment unavailable"}},
)
async def enroll(
    body: EnrollDevice, service: EnrollmentDependency, idem: IdempotentRequest, request: Request
) -> Response:
    if body.via is not None and not {"m2", "m6"} <= request.app.state.device_settings.features:
        raise MantleError(ErrorCode.NOT_FOUND, "Enrollment unavailable", status_code=404)
    draft = DeviceEnrollmentRequest(
        body.token.get_secret_value(),
        body.public_key,
        body.csr.get_secret_value(),
        body.inventory,
        body.excluded,
        body.client_version,
        body.protocol_versions,
        body.name,
        body.via,
    )

    async def create(work: UnitOfWork | None) -> WriteResponse:
        device = await service.enroll(draft, work=work)
        return WriteResponse(201, EnrollmentReply(**asdict(device)).model_dump(mode="json"))

    response = await idem.execute(None, cast(JsonValue, await request.json()), create)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post(
    "/{device_id}/revoke",
    status_code=204,
    openapi_extra={**_WRITE, "x-mantle-step-up": True},
    responses={
        **_ERRORS,
        401: {
            "model": ErrorEnvelope,
            "description": "Browser session or recent confirmation required",
        },
        403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
        404: {"model": ErrorEnvelope, "description": "Device unavailable"},
    },
)
async def revoke(
    device_id: UUID,
    principal: RecentPrincipal,
    idem: IdempotentRequest,
    request: Request,
    background: BackgroundTasks,
    service: TokenDependency,
) -> Response:
    db = await identity_database(request)
    clock: Clock = request.app.state.device_clock
    store = PostgresDeviceRegistry(db, PostgresEventLog(db, clock))
    tenant = principal.tenant()
    # What the experiment SDK on this device was given ends with the device.
    given = await device_tokens(service, principal, device_id, clock.now())

    async def apply(work: UnitOfWork | None) -> WriteResponse:
        if not await store.revoke(tenant, device_id, clock.now(), work=work):
            raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)
        for item in given:
            await service.revoke(principal, item.info.id, work=work)
        return WriteResponse(204, None)

    response = await idem.execute(tenant, None, apply)
    if response.status_code == 204:
        links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
        if links is not None:
            background.add_task(refresh_after_revocation, links, device_id)
    response.headers["Cache-Control"] = "no-store"
    return response


def install(app: FastAPI, settings: Settings, clock: Clock, ids: IdSource) -> None:
    app.state.device_settings = settings
    app.state.device_clock = clock
    app.state.device_ids = ids
    app.state.device_authority = None
    app.include_router(router)
