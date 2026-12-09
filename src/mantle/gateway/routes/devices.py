"""HTTP entry points for creating and redeeming device enrollment tokens."""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, StringConstraints

from mantle.core.device_pki import DeviceAuthority
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.settings import Settings
from mantle.fabric.enrollment import DeviceEnrollmentRequest, EnrollmentService
from mantle.fabric.links import DeviceLinks
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.devices_protocol import EnrollmentHints
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork

from ..authentication import RecentPrincipal, identity_database
from ..device_links import refresh_after_revocation
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/devices", tags=["devices"])
_WRITE = {"x-mantle-idempotent": True}
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorEnvelope, "description": "Invalid request body"},
    409: {"model": ErrorEnvelope, "description": "Idempotent request in progress"},
    422: {"model": ErrorEnvelope, "description": "Invalid enrollment request"},
    503: {"model": ErrorEnvelope, "description": "Device enrollment unavailable"},
}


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
    public_key: str = Field(min_length=44, max_length=44)
    csr: SecretStr = Field(min_length=1, max_length=8192)
    inventory: JsonObject = Field(max_length=9)
    excluded: tuple[str, ...] = Field(default=(), max_length=9)
    client_version: str = Field(max_length=64, pattern=r"^[0-9A-Za-z][0-9A-Za-z_.+\-]*$")
    protocol_versions: tuple[Annotated[int, Field(strict=True, ge=1, le=255)], ...] = Field(
        min_length=1, max_length=16
    )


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
    draft = DeviceEnrollmentRequest(
        body.token.get_secret_value(),
        body.public_key,
        body.csr.get_secret_value(),
        body.inventory,
        body.excluded,
        body.client_version,
        body.protocol_versions,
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
) -> Response:
    db = await identity_database(request)
    clock: Clock = request.app.state.device_clock
    store = PostgresDeviceRegistry(db, PostgresEventLog(db, clock))
    tenant = principal.tenant()

    async def apply(work: UnitOfWork | None) -> WriteResponse:
        if not await store.revoke(tenant, device_id, clock.now(), work=work):
            raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)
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
