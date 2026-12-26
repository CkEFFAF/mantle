"""Personal routing profiles: profile name → ordered bindings with conditions (M2-11)."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.models.local_completion import LOCAL_BACKGROUND_PROFILES
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.providers import PostgresProviderStore
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.routing_protocol import ProfileConflict, ProfileNotFound, RoutingProfile
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_protocol import (
    HOSTED_DAILY_MICROUSD,
    HostedPreference,
    HostedPreferenceConflict,
    HostedTarget,
    HostedTargetUnavailable,
)

from ..authentication import BrowserPrincipal, identity_database
from ..hosted_embeddings import can_embed
from ..model_router import model_router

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


class HostedBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    account_id: UUID
    model: ModelName


class HostedSettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selection: HostedBinding | None
    version: int = Field(ge=0, le=2_147_483_646, strict=True)


class HostedSettingsReply(BaseModel):
    available: bool
    selection: HostedBinding | None
    version: int
    candidates: list[HostedBinding]
    daily_limit_microusd: int
    used_or_reserved_microusd: int


class BackgroundReply(BaseModel):
    profile: str
    source: Literal["chosen", "device", "hosted", "none"]
    """Who does this work now; ``none`` means it waits, or for ``embed`` that search uses words."""
    problem: str | None
    """Why the chosen model could not answer last time."""
    waiting: int | None = None
    """For ``embed``: past conversations the semantic index does not cover yet."""
    waiting_memories: int | None = None
    """Active personal memories missing an embedding for the selected model."""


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


async def hosted_store(request: Request) -> PostgresUsageStore:
    database = await identity_database(request)
    return PostgresUsageStore(database, PostgresEventLog(database, request.app.state.routing_clock))


HostedStore = Annotated[PostgresUsageStore, Depends(hosted_store)]


def _hosted_reply(
    preference: HostedPreference, candidates: list[HostedTarget], spent: int, *, available: bool
) -> HostedSettingsReply:
    return HostedSettingsReply(
        available=available,
        selection=None
        if preference.target is None
        else HostedBinding.model_validate(preference.target),
        version=preference.version,
        candidates=[HostedBinding.model_validate(target) for target in candidates],
        daily_limit_microusd=HOSTED_DAILY_MICROUSD,
        used_or_reserved_microusd=spent,
    )


def _events(request: Request, database: Database) -> PostgresEventLog:
    return PostgresEventLog(database, request.app.state.routing_clock)


@router.get("/background/status", openapi_extra=_WRITE, responses=_ERRORS)
async def background_status(
    request: Request, response: Response, principal: BrowserPrincipal
) -> list[BackgroundReply]:
    """Whether summaries and memory extraction have a model now, or are waiting for one."""
    response.headers["Cache-Control"] = "no-store"
    if not request.app.state.local_background_models:
        return []
    ctx = principal.tenant()
    database = await identity_database(request)
    models = await model_router(request)
    accounts = await PostgresProviderStore(database, _events(request, database)).list_accounts(ctx)
    source: Literal["chosen", "device", "none"] = "none"
    if any(map(can_embed, accounts)):
        source = "chosen"
    elif request.app.state.embedder is not None:
        source = "device"
    events = _events(request, database)
    model = request.app.state.embedding_model
    waiting = await PostgresEpisodeStore(database, events).waiting_embeddings(ctx, model)
    memories = await PostgresMemoryStore(database, events).waiting_embeddings(
        ctx, model, request.app.state.routing_clock.now()
    )
    index = BackgroundReply(
        profile="embed", source=source, problem=None, waiting=waiting, waiting_memories=memories
    )
    return [index] + [
        BackgroundReply(profile=name, source=state.source, problem=state.problem)
        for name in sorted(LOCAL_BACKGROUND_PROFILES)
        for state in [await models.background_state(ctx, name)]
    ]


@router.get("/background/hosted-fallback", openapi_extra=_WRITE, responses=_ERRORS)
async def get_hosted_fallback(
    request: Request, response: Response, principal: BrowserPrincipal, store: HostedStore
) -> HostedSettingsReply:
    response.headers["Cache-Control"] = "no-store"
    if not request.app.state.local_background_models:
        return _hosted_reply(HostedPreference(), [], 0, available=False)
    ctx = principal.tenant()
    clock: Clock = request.app.state.routing_clock
    candidates = await (await model_router(request)).hosted_targets(ctx)
    return _hosted_reply(
        await store.hosted_preference(ctx),
        candidates,
        await store.hosted_spent(ctx, clock.now().astimezone(UTC).date()),
        available=True,
    )


@router.put("/background/hosted-fallback", openapi_extra=_WRITE, responses=_ERRORS)
async def set_hosted_fallback(
    body: HostedSettingsBody,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: HostedStore,
) -> HostedSettingsReply:
    if not request.app.state.local_background_models:
        raise MantleError(ErrorCode.NOT_FOUND, "Hosted fallback unavailable", status_code=404)
    ctx: TenantContext = principal.tenant()
    clock: Clock = request.app.state.routing_clock
    binding = body.selection
    target = None if binding is None else HostedTarget(binding.account_id, binding.model)
    candidates = await (await model_router(request)).hosted_targets(ctx)
    now = clock.now()
    try:
        if target is not None and target not in candidates:
            raise HostedTargetUnavailable
        preference = await store.set_hosted_preference(ctx, target, body.version, now)
    except HostedTargetUnavailable:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Hosted fallback model unavailable", status_code=404
        ) from None
    except HostedPreferenceConflict as error:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The hosted fallback setting changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return _hosted_reply(
        preference,
        candidates,
        await store.hosted_spent(ctx, now.astimezone(UTC).date()),
        available=True,
    )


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
