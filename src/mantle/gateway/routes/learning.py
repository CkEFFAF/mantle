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
from mantle.core.tenancy import TenantContext
from mantle.learning.sources import ProposedLink, ProposedNode, Sources
from mantle.learning.web import Decision, Web
from mantle.substrate.database import Database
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
    Source,
    SourceKind,
    Space,
    SpaceKind,
)

from ..authentication import BrowserPrincipal, identity_database
from .duties import preflight, submit_learning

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


class SourceReply(_Body):
    id: UUID
    title: str
    kind: SourceKind
    space_id: UUID | None
    status: str
    added_nodes: int
    added_links: int
    created_at: datetime | None
    text: str | None = None


class SourceBody(_Body):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=200_000)
    kind: Literal["paste", "conversation"] = "paste"
    space_id: UUID | None = None
    extract_with: UUID | None = None
    """Run extraction without a chat turn. A legacy chat ID only verifies membership."""
    chat: UUID | None = None


class SourceCreated(_Body):
    source: SourceReply
    task_id: UUID | None


class RemovedReply(_Body):
    withdrawn_nodes: int
    withdrawn_links: int


def _source(s: Source, *, text: bool = False) -> SourceReply:
    return SourceReply(
        id=s.id,
        title=s.title,
        kind=s.kind,
        space_id=s.space_id,
        status=s.status,
        added_nodes=len(s.added_nodes),
        added_links=len(s.added_links),
        created_at=s.created_at,
        text=s.text if text else None,
    )


async def sources(request: Request) -> Sources:
    database = await identity_database(request)
    clock: Clock = request.app.state.learning_clock
    return Sources(PostgresLearningStore(database), request.app.state.learning_ids, clock.now)


SourceService = Annotated[Sources, Depends(sources)]


@router.get("/sources", openapi_extra=_READ, responses=_ERRORS)
async def list_sources(
    response: Response,
    principal: BrowserPrincipal,
    service: SourceService,
    space: UUID | None = None,
) -> list[SourceReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_source(s) for s in await service.store.sources(principal.tenant(), space)]


@router.get("/sources/{source_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_source(
    source_id: UUID, response: Response, principal: BrowserPrincipal, service: SourceService
) -> SourceReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _source(await service.store.get_source(principal.tenant(), source_id), text=True)
    except _HANDLED as error:
        _fail(error)


@router.post("/sources", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_source(
    body: SourceBody, request: Request, principal: BrowserPrincipal, service: SourceService
) -> SourceCreated:
    """Add a material; optionally hand it to a learning bot to extract points and links."""
    ctx = principal.tenant()
    bot = (
        await preflight(request, ctx, "learning.extract", body.extract_with, body.chat)
        if body.extract_with
        else None
    )
    try:
        made = await service.add(ctx, body.title, body.text, kind=body.kind, space_id=body.space_id)
    except _HANDLED as error:
        _fail(error)
    task_id = None
    if bot:
        task_id = await submit_learning(request, ctx, "learning.extract", made.id, bot)
    return SourceCreated(source=_source(made), task_id=task_id)


@router.delete("/sources/{source_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def remove_source(
    source_id: UUID, principal: BrowserPrincipal, service: SourceService
) -> RemovedReply:
    try:
        nodes, links = await service.remove(principal.tenant(), source_id)
    except _HANDLED as error:
        _fail(error)
    return RemovedReply(withdrawn_nodes=nodes, withdrawn_links=links)


def _proposals(raw: list[object], kind: str) -> list[object]:
    out: list[object] = []
    for item in raw:
        if not isinstance(item, dict):
            raise InvalidLearning(kind)
        try:
            if kind == "nodes":
                out.append(
                    ProposedNode(
                        str(item["label"]),
                        str(item.get("sense", "")),
                        str(item.get("gist", "")),
                        tuple(str(a) for a in item.get("aliases", []) or []),
                    )
                )
            else:
                out.append(
                    ProposedLink(
                        str(item["src"]),
                        str(item["dst"]),
                        item["type"],
                        float(item.get("confidence", 0.5)),
                        str(item.get("reason", "")),
                        str(item.get("quote", "")),
                    )
                )
        except (KeyError, TypeError, ValueError):
            raise InvalidLearning(kind) from None
    return out


def bot_callables(database: Database, clock: Clock, ids: IdSource):  # type: ignore[no-untyped-def]
    """The two callables the learning bot tools need, over the same composition as the routes."""
    store = PostgresLearningStore(database)
    service = Sources(store, ids, clock.now)
    graph_service = Web(store, ids, clock.now)

    async def suggest(
        ctx: TenantContext,
        source_id: UUID | None,
        space_id: UUID | None,
        nodes: list[object],
        links: list[object],
        trust: str,
    ) -> str:
        done = await service.apply(
            ctx,
            source_id,
            space_id,
            _proposals(nodes, "nodes"),  # type: ignore[arg-type]
            _proposals(links, "links"),  # type: ignore[arg-type]
            origin="material" if source_id else "ai",
            allow_auto=trust != "untrusted",
        )
        skipped = (
            f"；跳过 {len(done.skipped)} 项（{('、'.join(done.skipped[:5]))}）"
            if done.skipped
            else ""
        )
        return (
            f"新建知识点 {done.new_nodes} 个、对上已有 {done.matched_nodes} 个；"
            f"联系自动接入 {done.accepted} 条、等用户确认 {done.suggested} 条{skipped}。"
        )

    async def graph_text(ctx: TenantContext, space_id: UUID | None, query: str | None) -> str:
        if space_id is not None and not any(s.id == space_id for s in await store.spaces(ctx)):
            raise LearningNotFound
        found = await graph_service.graph(ctx, space_id=space_id)
        names = {n.id: n.label for n in found.nodes}
        nodes = [n for n in found.nodes if not query or query.casefold() in n.label.casefold()][
            :150
        ]
        state = {"confirmed": "已懂", "inferred": "可能懂", "unsure": "不太懂", "none": "要学"}
        lines = [
            f"- {n.label}{'（' + n.sense + '）' if n.sense else ''} [{state[n.known_state]}]"
            for n in nodes
        ]
        rel = {
            "pre": "先学",
            "cause": "导致",
            "part": "组成",
            "ana": "类比",
            "con": "对立",
            "ex": "例子",
        }
        links = [
            f"- {names.get(link.src, '?')} —{rel.get(link.type, link.type)}→ {names.get(link.dst, '?')}"
            for link in found.links[:200]
        ]
        return (
            f"知识点 {len(found.nodes)} 个：\n"
            + "\n".join(lines)
            + f"\n联系 {len(found.links)} 条（另有 {found.pending} 条等用户确认）：\n"
            + "\n".join(links)
        )

    async def explain_from_known(
        ctx: TenantContext, space_id: UUID | None, concept: str | None
    ) -> str:
        """Links from the concept to points the user already knows (≤ 5), the frame for 「用我懂的讲」."""
        wanted = (concept or "").strip().casefold()
        nodes = await store.nodes(ctx)
        target = next(
            (
                n
                for n in nodes
                if n.label.casefold() == wanted or wanted in (a.casefold() for a in n.aliases)
            ),
            None,
        )
        if target is None:
            return f"知识网里没有「{concept}」这个点。"
        known = {n.id: n for n in nodes if n.known_state in ("confirmed", "inferred")}
        links = [
            link
            for link in await store.links(ctx, node_ids=(target.id,))
            if link.verified and (link.src in known or link.dst in known)
        ][:5]
        if not links:
            return (
                f"「{target.label}」还没有连到你已懂的点：先补一条联系（类比、对立、前置最合适）。"
            )
        rel = {
            "pre": "先学",
            "cause": "导致",
            "part": "组成",
            "ana": "类比",
            "con": "对立",
            "ex": "例子",
        }
        lines = [
            f"- {known[o].label if (o := (link.dst if link.src == target.id else link.src)) in known else '?'}"
            f"（{rel.get(link.type, link.type)}）：{link.note or link.reason or ''}"
            for link in links
        ]
        return (
            f"「{target.label}」{('：' + target.gist) if target.gist else ''}\n连到已懂的点：\n"
            + "\n".join(lines)
            + "\n只用这些联系组织讲解，不要引入新事实。"
        )

    return suggest, graph_text, explain_from_known


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.learning_clock = clock
    app.state.learning_ids = ids
    app.include_router(router)
    from .learning_content import router as content_router

    app.include_router(content_router)
    from .learning_practice import router as practice_router

    app.include_router(practice_router)
    from .learning_exams import router as exams_router

    app.include_router(exams_router)
    from .learning_marks import router as marks_router

    app.include_router(marks_router)
    from .learning_inquiry import router as inquiry_router

    app.include_router(inquiry_router)
    from .learning_visuals import router as visuals_router

    app.include_router(visuals_router)
    from .learning_sites import router as sites_router

    app.include_router(sites_router)
    from .learning_research import router as research_sources_router

    app.include_router(research_sources_router)
