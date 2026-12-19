"""Learning knowledge web over HTTP (m31 §3.2; L-01): spaces, points, memberships, links, graph.

Browser sessions only for now (more conservative than the token grants m31 allows); token
access arrives with the ``learning.read`` / ``learning.write`` grants.
"""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.learning.web import Decision, Web
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    KnownState,
    LearningConflict,
    LearningNotFound,
    Link,
    LinkStatus,
    LinkType,
    Membership,
    MemberState,
    Node,
    Origin,
    Role,
    Settings,
    Space,
    SpaceKind,
)

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1/learning", tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SpaceReply(_Body):
    id: UUID
    title: str
    kind: SpaceKind
    trunk_order: list[UUID]
    version: int


class SpaceBody(_Body):
    title: str = Field(min_length=1, max_length=80)
    kind: SpaceKind = "hobby"
    trunk_order: list[UUID] = Field(default_factory=list, max_length=12)


class SpacePatch(_Body):
    version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=80)
    kind: SpaceKind | None = None
    trunk_order: list[UUID] | None = Field(default=None, max_length=12)


class NodeReply(_Body):
    id: UUID
    label: str
    sense: str
    gist: str
    aliases: list[str]
    known_state: KnownState
    version: int


class NodeBody(_Body):
    label: str = Field(min_length=1, max_length=60)
    sense: str = Field(default="", max_length=80)
    gist: str = Field(default="", max_length=400)
    aliases: list[str] = Field(default_factory=list, max_length=8)
    known_state: KnownState = "none"
    space_id: UUID | None = None
    """Also place the new point in this space (as a detail to learn)."""
    role: Role = "detail"


class NodePatch(_Body):
    version: int = Field(ge=1)
    label: str | None = Field(default=None, min_length=1, max_length=60)
    sense: str | None = Field(default=None, max_length=80)
    gist: str | None = Field(default=None, max_length=400)
    aliases: list[str] | None = Field(default=None, max_length=8)
    known_state: KnownState | None = None


class MembershipReply(_Body):
    space_id: UUID
    node_id: UUID
    role: Role
    state: MemberState
    joined_at: datetime | None


class MembershipBody(_Body):
    role: Role = "detail"
    state: MemberState = "todo"


class EvidenceReply(_Body):
    quote: str
    source_id: UUID | None


class LinkReply(_Body):
    id: UUID
    src: UUID
    dst: UUID
    type: LinkType
    note: str
    reason: str
    confidence: float
    origin: Origin
    status: LinkStatus
    verified: bool
    evidence: list[EvidenceReply]
    version: int


class LinkBody(_Body):
    src: UUID
    dst: UUID
    type: Literal["pre", "cause", "part", "ana", "con", "ex"]
    note: str = Field(default="", max_length=200)


class LinkPatch(_Body):
    version: int = Field(ge=1)
    type: Literal["pre", "cause", "part", "ana", "con", "ex"] | None = None
    note: str | None = Field(default=None, max_length=200)


class DecideItem(_Body):
    id: UUID
    action: Literal["accept", "ignore"]
    type: Literal["pre", "cause", "part", "ana", "con", "ex"] | None = None


class DecideBody(_Body):
    items: list[DecideItem] = Field(min_length=1, max_length=50)


class DecideResult(_Body):
    id: UUID
    result: str


class VerifyBody(_Body):
    version: int = Field(ge=1)
    correct: bool


class GraphReply(_Body):
    nodes: list[NodeReply]
    links: list[LinkReply]
    memberships: list[MembershipReply]
    suggestions: list[LinkReply]
    pending: int
    unverified: int


class PathReply(_Body):
    path: list[UUID] | None
    hops: int | None


class SettingsReply(_Body):
    auto_threshold: float
    auto_types: list[LinkType]
    ask_batch: int
    auto_calibrate: bool
    version: int


class SettingsBody(_Body):
    version: int = Field(ge=0)
    auto_threshold: float = Field(ge=0.70, le=0.95)
    auto_types: list[Literal["pre", "cause", "part", "ana", "con", "ex"]] = Field(max_length=6)
    ask_batch: int = Field(ge=3, le=10)
    auto_calibrate: bool = True


def _space(s: Space) -> SpaceReply:
    return SpaceReply(
        id=s.id, title=s.title, kind=s.kind, trunk_order=list(s.trunk_order), version=s.version
    )


def _node(n: Node) -> NodeReply:
    return NodeReply(
        id=n.id,
        label=n.label,
        sense=n.sense,
        gist=n.gist,
        aliases=list(n.aliases),
        known_state=n.known_state,
        version=n.version,
    )


def _member(m: Membership) -> MembershipReply:
    return MembershipReply(
        space_id=m.space_id, node_id=m.node_id, role=m.role, state=m.state, joined_at=m.joined_at
    )


def _link(link: Link) -> LinkReply:
    return LinkReply(
        id=link.id,
        src=link.src,
        dst=link.dst,
        type=link.type,
        note=link.note,
        reason=link.reason,
        confidence=link.confidence,
        origin=link.origin,
        status=link.status,
        verified=link.verified,
        evidence=[EvidenceReply(quote=e.quote, source_id=e.source_id) for e in link.evidence],
        version=link.version,
    )


def _settings(s: Settings) -> SettingsReply:
    return SettingsReply(
        auto_threshold=s.auto_threshold,
        auto_types=list(s.auto_types),
        ask_batch=s.ask_batch,
        auto_calibrate=s.auto_calibrate,
        version=s.version,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LearningConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed since it was read, or already exists",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidLearning):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (LearningNotFound, LearningConflict, InvalidLearning)


async def web(request: Request) -> Web:
    database = await identity_database(request)
    clock: Clock = request.app.state.learning_clock
    ids: IdSource = request.app.state.learning_ids
    return Web(PostgresLearningStore(database), ids, clock.now)


Service = Annotated[Web, Depends(web)]


@router.get("/spaces", openapi_extra=_READ, responses=_ERRORS)
async def list_spaces(
    response: Response, principal: BrowserPrincipal, service: Service
) -> list[SpaceReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_space(s) for s in await service.store.spaces(principal.tenant())]


@router.post("/spaces", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_space(
    body: SpaceBody, principal: BrowserPrincipal, service: Service
) -> SpaceReply:
    space = Space(service.new_id(), body.title, body.kind, tuple(body.trunk_order))
    try:
        return _space(await service.store.save_space(principal.tenant(), space, service.now()))
    except _HANDLED as error:
        _fail(error)


@router.patch("/spaces/{space_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_space(
    space_id: UUID, body: SpacePatch, principal: BrowserPrincipal, service: Service
) -> SpaceReply:
    ctx = principal.tenant()
    try:
        current = next((s for s in await service.store.spaces(ctx) if s.id == space_id), None)
        if current is None:
            raise LearningNotFound
        changed = replace(
            current,
            title=body.title if body.title is not None else current.title,
            kind=body.kind or current.kind,
            trunk_order=tuple(body.trunk_order)
            if body.trunk_order is not None
            else current.trunk_order,
        )
        return _space(
            await service.store.save_space(ctx, changed, service.now(), expected=body.version)
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/spaces/{space_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_space(space_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_space(principal.tenant(), space_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/nodes", openapi_extra=_READ, responses=_ERRORS)
async def list_nodes(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    q: Annotated[str | None, Query(max_length=60)] = None,
) -> list[NodeReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_node(n) for n in await service.store.nodes(principal.tenant(), text=q)]


@router.post("/nodes", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_node(body: NodeBody, principal: BrowserPrincipal, service: Service) -> NodeReply:
    ctx = principal.tenant()
    node = Node(
        service.new_id(), body.label, body.sense, body.gist, tuple(body.aliases), body.known_state
    )
    try:
        if body.space_id is not None and not any(
            s.id == body.space_id for s in await service.store.spaces(ctx)
        ):
            raise LearningNotFound
        made = await service.store.save_node(ctx, node, service.now())
        if body.space_id is not None:
            await service.store.set_membership(
                ctx, Membership(body.space_id, made.id, body.role, "todo"), service.now()
            )
    except _HANDLED as error:
        _fail(error)
    return _node(made)


@router.patch("/nodes/{node_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_node(
    node_id: UUID, body: NodePatch, principal: BrowserPrincipal, service: Service
) -> NodeReply:
    ctx = principal.tenant()
    try:
        found = await service.store.nodes(ctx, ids=(node_id,))
        if not found:
            raise LearningNotFound
        current = found[0]
        changed = replace(
            current,
            label=body.label if body.label is not None else current.label,
            sense=body.sense if body.sense is not None else current.sense,
            gist=body.gist if body.gist is not None else current.gist,
            aliases=tuple(body.aliases) if body.aliases is not None else current.aliases,
            known_state=body.known_state or current.known_state,
        )
        return _node(
            await service.store.save_node(ctx, changed, service.now(), expected=body.version)
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/nodes/{node_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_node(node_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_node(principal.tenant(), node_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.put("/spaces/{space_id}/nodes/{node_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def place_node(
    space_id: UUID,
    node_id: UUID,
    body: MembershipBody,
    principal: BrowserPrincipal,
    service: Service,
) -> MembershipReply:
    try:
        saved = await service.store.set_membership(
            principal.tenant(), Membership(space_id, node_id, body.role, body.state), service.now()
        )
    except _HANDLED as error:
        _fail(error)
    return _member(saved)


@router.delete(
    "/spaces/{space_id}/nodes/{node_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS
)
async def unplace_node(
    space_id: UUID, node_id: UUID, principal: BrowserPrincipal, service: Service
) -> Response:
    try:
        await service.store.remove_membership(principal.tenant(), space_id, node_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/graph", openapi_extra=_READ, responses=_ERRORS)
async def graph(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    space: UUID | None = None,
    include_todo: bool = True,
) -> GraphReply:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    if space is not None and not any(s.id == space for s in await service.store.spaces(ctx)):
        _fail(LearningNotFound())
    found = await service.graph(ctx, space_id=space, include_todo=include_todo)
    return GraphReply(
        nodes=[_node(n) for n in found.nodes],
        links=[_link(link) for link in found.links],
        memberships=[_member(m) for m in found.memberships],
        suggestions=[_link(link) for link in found.suggestions],
        pending=found.pending,
        unverified=found.unverified,
    )


@router.get("/graph/path", openapi_extra=_READ, responses=_ERRORS)
async def graph_path(
    principal: BrowserPrincipal,
    service: Service,
    start: Annotated[UUID, Query(alias="from")],
    end: Annotated[UUID, Query(alias="to")],
) -> PathReply:
    try:
        found = await service.path(principal.tenant(), start, end)
    except _HANDLED as error:
        _fail(error)
    return PathReply(path=found, hops=len(found) - 1 if found else None)


@router.post("/links", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_link(body: LinkBody, principal: BrowserPrincipal, service: Service) -> LinkReply:
    link = Link(service.new_id(), body.src, body.dst, body.type, note=body.note)
    try:
        return _link(await service.connect(principal.tenant(), link))
    except _HANDLED as error:
        _fail(error)


@router.patch("/links/{link_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_link(
    link_id: UUID, body: LinkPatch, principal: BrowserPrincipal, service: Service
) -> LinkReply:
    ctx = principal.tenant()
    try:
        current = await service.store.get_link(ctx, link_id)
        changed = replace(
            current,
            type=body.type or current.type,
            note=body.note if body.note is not None else current.note,
        )
        return _link(
            await service.store.save_link(ctx, changed, service.now(), expected=body.version)
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/links/{link_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_link(link_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_link(principal.tenant(), link_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post("/links/decide", openapi_extra=_WRITE, responses=_ERRORS)
async def decide_links(
    body: DecideBody, principal: BrowserPrincipal, service: Service
) -> list[DecideResult]:
    results = await service.decide(
        principal.tenant(), [Decision(i.id, i.action, i.type) for i in body.items]
    )
    return [DecideResult(id=key, result=result) for key, result in results]


@router.post("/links/{link_id}/verify", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def verify_link(
    link_id: UUID, body: VerifyBody, principal: BrowserPrincipal, service: Service
) -> Response:
    try:
        await service.verify(principal.tenant(), link_id, body.correct, body.version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/settings", openapi_extra=_READ, responses=_ERRORS)
async def get_settings(principal: BrowserPrincipal, service: Service) -> SettingsReply:
    return _settings(await service.store.settings(principal.tenant()))


@router.put("/settings", openapi_extra=_WRITE, responses=_ERRORS)
async def put_settings(
    body: SettingsBody, principal: BrowserPrincipal, service: Service
) -> SettingsReply:
    wanted = Settings(
        body.auto_threshold, tuple(body.auto_types), body.ask_batch, body.auto_calibrate
    )
    try:
        saved = await service.store.save_settings(
            principal.tenant(), wanted, service.now(), expected=body.version
        )
    except _HANDLED as error:
        _fail(error)
    return _settings(saved)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.learning_clock = clock
    app.state.learning_ids = ids
    app.include_router(router)
