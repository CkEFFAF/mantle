"""Personal routing profiles: profile name → ordered bindings with conditions (M2-11)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.routing_protocol import ProfileConflict, ProfileNotFound, RoutingProfile

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1/routing", tags=["routing"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Routing profile unavailable"},
    409: {"model": ErrorEnvelope, "description": "The profile changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid routing profile"},
    503: {"model": ErrorEnvelope, "description": "Routing storage unavailable"},
}
_WRITE = {"x-mantle-idempotent": False}
ProfileName = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
ModelName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:/@-]{1,128}$")]
Prefix = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class BindingConditions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capabilities: list[Literal["tools", "json", "vision", "reasoning"]] = Field(
        default_factory=list, max_length=4
    )
    max_cost_per_call: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=6)] | None = (
        None
    )
    min_quota_headroom: Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)] | None = None
    avoid_peak: bool = False
    projects: list[Prefix] = Field(default_factory=list, max_length=20)


class BindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: UUID
    model: ModelName
    conditions: BindingConditions = Field(default_factory=BindingConditions)


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int | None = Field(default=None, ge=1)
    """Omit to create the profile; give the current version to replace it."""
    bindings: list[BindingBody] = Field(min_length=1, max_length=32)


class ProfileReply(BaseModel):
    profile: str
    bindings: list[BindingBody]
    version: int
    updated_at: datetime


def _reply(profile: RoutingProfile) -> ProfileReply:
    return ProfileReply(
        profile=profile.profile,
        bindings=[BindingBody.model_validate(raw) for raw in profile.bindings],
        version=profile.version,
        updated_at=profile.updated_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, ProfileConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The profile changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Routing profile unavailable", status_code=404) from None


async def routing_store(request: Request) -> PostgresRoutingStore:
    return PostgresRoutingStore(await identity_database(request))


Store = Annotated[PostgresRoutingStore, Depends(routing_store)]


@router.get("", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def list_profiles(
    response: Response, principal: BrowserPrincipal, store: Store
) -> list[ProfileReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_reply(profile) for profile in await store.profiles(principal.tenant())]


@router.put("/{profile}", openapi_extra=_WRITE, responses=_ERRORS)
async def put_profile(
    profile: ProfileName,
    body: ProfileBody,
    request: Request,
    principal: BrowserPrincipal,
    store: Store,
) -> ProfileReply:
    clock: Clock = request.app.state.routing_clock
    bindings = [binding.model_dump(mode="json") for binding in body.bindings]
    try:
        stored = await store.put(principal.tenant(), profile, bindings, body.version, clock.now())
    except ProfileConflict as error:
        _fail(error)
    return _reply(stored)


@router.delete("/{profile}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_profile(
    profile: ProfileName, principal: BrowserPrincipal, store: Store
) -> Response:
    try:
        await store.delete(principal.tenant(), profile)
    except ProfileNotFound as error:
        _fail(error)
    return Response(status_code=204)


def install(app: FastAPI, *, clock: Clock) -> None:
    app.state.routing_clock = clock
    app.include_router(router)
