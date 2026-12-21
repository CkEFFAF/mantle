"""References with snapshots, their resolution, backlinks and pins (M2-05)."""

from datetime import datetime
from typing import Annotated, Literal, NoReturn
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.refs_protocol import (
    InvalidRef,
    Pin,
    Ref,
    RefDraft,
    RefForbidden,
    RefKind,
    RefNotFound,
)
from mantle.substrate.scopes import PostgresScopeStore

from ..authentication import (
    BrowserPrincipal,
    CurrentPrincipal,
    authorize_scope,
    identity_database,
)
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1", tags=["references"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Not allowed to add references here"},
    404: {"model": ErrorEnvelope, "description": "Reference, scope or target unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid reference or pin"},
    503: {"model": ErrorEnvelope, "description": "Reference storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}
ScopeId = Annotated[str, StringConstraints(min_length=3, max_length=1024)]
TargetId = Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class CreateRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ScopeId
    kind: RefKind
    target: TargetId


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[UUID] = Field(min_length=1, max_length=100)


class PinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ScopeId
    ref_id: UUID
    position: int = Field(default=0, ge=0, le=999)


class RefReply(BaseModel):
    id: UUID
    scope_id: str
    kind: RefKind
    target: str
    snapshot: dict[str, JsonValue]
    created_by: UUID
    created_at: datetime


class ResolvedRef(BaseModel):
    ref: RefReply
    status: Literal["resolved", "unavailable"]
    current: dict[str, JsonValue] | None = None


class PinReply(BaseModel):
    ref: RefReply
    position: int
    pinned_by: UUID
    created_at: datetime


def _reply(ref: Ref, *, external: bool = False) -> RefReply:
    return RefReply(
        id=ref.id,
        scope_id=ref.scope_id,
        kind=ref.kind,
        target=ref.target_id,
        snapshot={} if external and ref.kind == "memory" else ref.snapshot,
        created_by=ref.created_by,
        created_at=ref.created_at,
    )


def _pin(pin: Pin, *, external: bool = False) -> PinReply:
    return PinReply(
        ref=_reply(pin.ref, external=external),
        position=pin.position,
        pinned_by=pin.pinned_by,
        created_at=pin.created_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, RefForbidden):
        raise MantleError(
            ErrorCode.FORBIDDEN, "Not allowed to add references here", status_code=403
        ) from None
    if isinstance(error, InvalidRef):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid reference or pin", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Reference unavailable", status_code=404) from None


class Targets:
    """Read a reference target with the caller's own visibility."""

    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._records = PostgresRecordStore(database, events)
        self._memory = PostgresMemoryStore(database, events)
        self._scopes = PostgresScopeStore(database, events)

    async def snapshot(
        self, ctx: TenantContext, kind: RefKind, target: str, *, external: bool = False
    ) -> JsonObject | None:
        if kind == "url":
            parts = urlsplit(target)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise InvalidRef
            return {"title": target[:200], "url": target}
        if kind == "scope":
            scope = await self._scopes.get(ctx, target)
            if scope is None:
                return None
            return {"title": scope.title or scope.id, "kind": scope.kind}
        try:
            target_id = UUID(target)
        except ValueError:
            raise InvalidRef from None
        if kind == "record":
            record = await self._records.get(ctx, target_id)
            if record is None:
                return None
            return {
                "title": record.title,
                "type": record.type,
                "version": record.version,
                "updated_at": record.updated_at.isoformat(),
            }
        item = await self._memory.get(ctx, target_id, bot_id=UUID(int=0) if external else None)
        if item is None:
            return None
        return {"title": item.summary or item.content[:120], "kind": item.kind}


class Services:
    def __init__(self, store: PostgresRefStore, targets: Targets) -> None:
        self.store = store
        self.targets = targets


async def services(request: Request) -> Services:
    database = await identity_database(request)
    clock: Clock = request.app.state.ref_clock
    events = PostgresEventLog(database, clock)
    return Services(PostgresRefStore(database, events), Targets(database, events))


ServicesDependency = Annotated[Services, Depends(services)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.ref_clock
    return clock.now()


async def _read_scope(request: Request, principal: Principal, scope: str) -> None:
    await authorize_scope(request, principal, GrantOperation.SCOPES_READ, scope)


@router.post(
    "/refs",
    status_code=201,
    response_model=RefReply,
    openapi_extra={**_WRITE, "x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def create_ref(
    body: CreateRef,
    request: Request,
    principal: CurrentPrincipal,
    services: ServicesDependency,
    idem: IdempotentRequest,
) -> Response:
    await authorize_scope(request, principal, GrantOperation.SCOPES_WRITE, body.scope)
    tenant = principal.tenant()
    ids: IdSource = request.app.state.ref_ids
    now = _now(request)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        try:
            snapshot = await services.targets.snapshot(
                tenant, body.kind, body.target, external=principal.kind is not PrincipalKind.SESSION
            )
            if snapshot is None:
                raise RefNotFound
            draft = RefDraft(ids(), body.scope, body.kind, body.target, snapshot)
            ref = await services.store.create(
                tenant, draft, now, work=work, source=principal.content_source()
            )
        except (RefNotFound, RefForbidden, InvalidRef) as error:
            _fail(error)
        return WriteResponse(201, _reply(ref).model_dump(mode="json"))

    return await idem.execute(tenant, body.model_dump(mode="json"), create)


@router.get("/refs/backlinks", openapi_extra=_READ, responses=_ERRORS)
async def backlinks(
    response: Response,
    principal: BrowserPrincipal,
    services: ServicesDependency,
    kind: RefKind,
    target: Annotated[str, Query(min_length=1, max_length=2048)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RefReply]:
    response.headers["Cache-Control"] = "no-store"
    refs = await services.store.backlinks(principal.tenant(), kind, target, limit=limit)
    return [_reply(ref) for ref in refs]


@router.post("/refs/resolve", openapi_extra=_READ, responses=_ERRORS)
async def resolve_refs(
    body: ResolveBody,
    response: Response,
    principal: BrowserPrincipal,
    services: ServicesDependency,
) -> list[ResolvedRef]:
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    resolved = []
    for ref in await services.store.get_many(tenant, tuple(body.ids)):
        try:
            current = await services.targets.snapshot(tenant, ref.kind, ref.target_id)
        except InvalidRef:
            current = None
        resolved.append(
            ResolvedRef(
                ref=_reply(ref),
                status="unavailable" if current is None else "resolved",
                current=current,
            )
        )
    return resolved


@router.get("/refs/{ref_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_ref(
    ref_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    services: ServicesDependency,
) -> RefReply:
    response.headers["Cache-Control"] = "no-store"
    ref = await services.store.get(principal.tenant(), ref_id)
    if ref is None:
        _fail(RefNotFound())
    await _read_scope(request, principal, ref.scope_id)
    return _reply(ref, external=principal.kind is not PrincipalKind.SESSION)


@router.get("/pins", openapi_extra=_READ, responses=_ERRORS)
async def list_pins(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    services: ServicesDependency,
    scope: Annotated[str, Query(min_length=3, max_length=1024)],
) -> list[PinReply]:
    response.headers["Cache-Control"] = "no-store"
    await _read_scope(request, principal, scope)
    try:
        return [
            _pin(pin, external=principal.kind is not PrincipalKind.SESSION)
            for pin in await services.store.pins(principal.tenant(), scope)
        ]
    except RefNotFound as error:
        _fail(error)


@router.put("/pins", openapi_extra=_WRITE, responses=_ERRORS)
async def pin_ref(
    body: PinBody, request: Request, principal: CurrentPrincipal, services: ServicesDependency
) -> PinReply:
    await authorize_scope(request, principal, GrantOperation.SCOPES_WRITE, body.scope)
    try:
        pin = await services.store.pin(
            principal.tenant(),
            body.scope,
            body.ref_id,
            body.position,
            _now(request),
            source=principal.content_source(),
        )
    except (RefNotFound, RefForbidden, InvalidRef) as error:
        _fail(error)
    return _pin(pin, external=principal.kind is not PrincipalKind.SESSION)


@router.delete("/pins", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def unpin_ref(
    request: Request,
    principal: CurrentPrincipal,
    services: ServicesDependency,
    scope: Annotated[str, Query(min_length=3, max_length=1024)],
    ref_id: UUID,
) -> Response:
    await authorize_scope(request, principal, GrantOperation.SCOPES_WRITE, scope)
    try:
        await services.store.unpin(
            principal.tenant(), scope, ref_id, source=principal.content_source()
        )
    except (RefNotFound, RefForbidden) as error:
        _fail(error)
    return Response(status_code=204)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.ref_clock = clock
    app.state.ref_ids = ids
    app.include_router(router)
