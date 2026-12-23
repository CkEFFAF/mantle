"""User-written memory, recall and feedback (M2-04)."""

import base64
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.context.memory_access import bounded_recall, decide_sensitive
from mantle.context.protocol import KnowledgeBoundary
from mantle.core import context
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.core.trust import content_trust, recorded_origin
from mantle.runtime.memory_defaults import read_roots
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import bot_scope
from mantle.substrate.context_protocol import MemoryUse
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import ActorVia, EventActor, EventDraft
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_grants import PostgresMemoryGrantStore
from mantle.substrate.memory_grants_protocol import Decision, MemoryGrant
from mantle.substrate.memory_protocol import (
    InvalidMemory,
    MemoryBrowse,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryItem,
    MemoryKind,
    MemoryNotFound,
    MemoryStatus,
    MemoryTier,
    Readers,
    RecallQuery,
    Sensitivity,
    Signal,
)
from mantle.substrate.memory_writer_protocol import (
    LineageEntry,
    MemoryAnswer,
    MemoryQuestion,
    UndoTarget,
)
from mantle.substrate.protocol import Owner, UnitOfWork
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import (
    BrowserPrincipal,
    CurrentPrincipal,
    authorize_scope,
    identity_database,
    require_step_up,
)
from ..idempotency import IdempotentRequest, WriteResponse
from ..memory_writes import memory_writer_store
from ..model_router import model_router, query_embedding

router = APIRouter(prefix="/v1/memory", tags=["memory"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Not allowed to change this memory"},
    404: {"model": ErrorEnvelope, "description": "Memory or scope unavailable"},
    409: {"model": ErrorEnvelope, "description": "The memory changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid memory or recall request"},
    503: {"model": ErrorEnvelope, "description": "Memory storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_PAT_READ = {**_READ, "x-mantle-grant": GrantOperation.MEMORY_RECALL.value}
_WRITE = {"x-mantle-idempotent": False}
_AUDIT_CHANNEL: dict[PrincipalKind, ActorVia] = {
    PrincipalKind.SESSION: "session",
    PrincipalKind.PAT: "pat",
    PrincipalKind.DEVICE: "device",
    PrincipalKind.AGENT: "agent",
}
ScopeId = Annotated[str, StringConstraints(min_length=3, max_length=1024)]
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Summary = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class ReaderChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["all_bots", "none", "bots"]
    bot_ids: list[UUID] = Field(default_factory=list, max_length=128)

    def selection(self) -> Readers:
        try:
            return Readers(self.mode, tuple(self.bot_ids))
        except InvalidMemory as error:
            _fail(error)


class RememberBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ScopeId
    sensitivity: Sensitivity | None = None
    readers: ReaderChoice | None = None
    kind: MemoryKind = "fact"
    content: Content
    summary: Summary | None = None
    importance: float = Field(default=0.5, ge=0, le=1)
    valid_until: AwareDatetime | None = None


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    sensitivity: Sensitivity | None = None
    readers: ReaderChoice | None = None
    content: Content | None = None
    summary: Summary | None = None
    kind: MemoryKind | None = None
    importance: float | None = Field(default=None, ge=0, le=1)
    valid_until: AwareDatetime | None = None


class AnswerMemoryQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: MemoryAnswer


class RecallBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_id: UUID | None = None
    scopes: list[ScopeId] = Field(min_length=1, max_length=16)
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    kinds: list[MemoryKind] = Field(default_factory=list, max_length=8)
    descendants: bool = True
    limit: int = Field(default=10, ge=1, le=50)


class FeedbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal: Signal
    version: int | None = Field(default=None, ge=1)


class MemoryReply(BaseModel):
    id: UUID
    owner_kind: Literal["user", "group", "global"]
    owner_id: UUID
    sensitivity: Sensitivity
    readers: Readers | None
    scope_id: str
    kind: MemoryKind
    content: str
    summary: str | None
    importance: float
    confidence: float
    trust: Literal["trusted", "internal", "untrusted"]
    provenance: dict[str, JsonValue]
    status: MemoryStatus
    tier: MemoryTier
    episode_id: UUID | None
    valid_until: datetime | None
    last_used_at: datetime | None
    use_count: int
    feedback: int
    version: int
    created_at: datetime
    updated_at: datetime


class BrowseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    status: MemoryStatus = "active"
    kind: MemoryKind | None = None
    tier: MemoryTier | None = None
    scope: ScopeId | None = None
    weekly: bool = False
    cursor: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=40, ge=1, le=100)


class MemoryDetail(MemoryReply):
    latest_use: MemoryUse | None = None
    lineage: tuple[LineageEntry, ...] = ()


class MemoryPage(BaseModel):
    items: list[MemoryReply]
    next_cursor: str | None = None


class RecallHit(BaseModel):
    memory: MemoryReply
    score: float
    parts: dict[str, float]


def _reply(item: MemoryItem, reader: UUID) -> MemoryReply:
    trust = content_trust(item.trust, item.provenance, reader=reader)
    return MemoryReply(
        id=item.id,
        owner_kind=item.owner.kind,
        owner_id=item.owner.id,
        sensitivity=item.sensitivity,
        readers=item.readers if item.owner.id == reader else None,
        scope_id=item.scope_id,
        kind=item.kind,
        content=item.content,
        summary=item.summary,
        importance=item.importance,
        confidence=item.confidence,
        trust=trust,
        provenance=recorded_origin(item.provenance, f"memory:{item.id}"),
        status=item.status,
        tier=item.visible_tier(reader),
        episode_id=item.episode_id,
        valid_until=item.valid_until,
        last_used_at=item.last_used_at,
        use_count=item.use_count,
        feedback=item.feedback,
        version=item.version,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, MemoryForbidden):
        raise MantleError(
            ErrorCode.FORBIDDEN, "Not allowed to change this memory", status_code=403
        ) from None
    if isinstance(error, MemoryConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The memory changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidMemory):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid memory or recall request", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Memory unavailable", status_code=404) from None


def _cursor(item: MemoryItem) -> str:
    raw = f"{item.updated_at.isoformat()}|{item.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _before(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        at, _, memory_id = raw.partition("|")
        moment = datetime.fromisoformat(at)
        if moment.utcoffset() is None:
            raise ValueError
        return moment, UUID(memory_id)
    except ValueError:
        _fail(InvalidMemory())


async def memory_store(request: Request, principal: CurrentPrincipal) -> PostgresMemoryStore:
    database = await identity_database(request)
    clock: Clock = request.app.state.memory_clock
    return PostgresMemoryStore(
        database,
        PostgresEventLog(database, clock),
        token_id=principal.token_id,
        embedding_model=request.app.state.embedding_model,
        collect_evaluations=request.app.state.local_background_models
        and principal.kind is PrincipalKind.SESSION,
    )


StoreDependency = Annotated[PostgresMemoryStore, Depends(memory_store)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.memory_clock
    return clock.now()


async def _audit_read(
    request: Request,
    principal: Principal,
    *,
    memory_id: UUID | None = None,
    scope_id: str | None = None,
    count: int | None = None,
    denied: ErrorCode | None = None,
) -> None:
    """Capture only authorized scope IDs and fixed access metadata."""
    if denied is not None:
        memory_id = scope_id = count = None
    owner = Owner.user(principal.user_id)
    personal = f"user:{principal.user_id}"
    clock: Clock = request.app.state.memory_clock
    events = PostgresEventLog(await identity_database(request), clock)
    request_id = context.request_id.get()
    await events.append(
        principal.tenant(),
        EventDraft(
            owner,
            EventActor("user", principal.user_id, _AUDIT_CHANNEL[principal.kind]),
            "memory.read",
            {
                "outcome": "allowed" if denied is None else "denied",
                "memory_id": None if memory_id is None else str(memory_id),
                "count": count,
                "reason": None if denied is None else denied.value,
                "shared_scope_id": scope_id if scope_id and scope_id.startswith("group:") else None,
            },
            scope_id if scope_id and scope_id.partition("/")[0] == personal else None,
            UUID(request_id) if request_id else None,
        ),
    )


async def _authorize_read(
    request: Request, principal: Principal, scope: str, *, descendants: bool = False
) -> None:
    try:
        await authorize_scope(
            request,
            principal,
            GrantOperation.MEMORY_RECALL,
            scope,
            include_descendants=descendants,
        )
    except MantleError as error:
        # The token service already records grant rejections with its own rate limit.
        if principal.kind is PrincipalKind.SESSION and error.code in (
            ErrorCode.NOT_FOUND,
            ErrorCode.SCOPE_FORBIDDEN,
            ErrorCode.FORBIDDEN,
        ):
            await _audit_read(request, principal, denied=error.code)
        raise


def _reader(principal: Principal) -> UUID | None:
    return None if principal.kind is PrincipalKind.SESSION else UUID(int=0)


def _manage_access(principal: Principal, body: RememberBody | UpdateBody, personal: bool) -> None:
    if {"readers", "sensitivity"} & body.model_fields_set:
        if _reader(principal) is not None or not personal:
            _fail(MemoryForbidden())
        if "sensitivity" in body.model_fields_set and body.sensitivity is None:
            _fail(InvalidMemory())


async def _changeable(
    request: Request, principal: Principal, store: PostgresMemoryStore, memory_id: UUID
) -> MemoryItem:
    item = await store.get(principal.tenant(), memory_id, bot_id=_reader(principal))
    if item is None:
        _fail(MemoryNotFound())
    await authorize_scope(request, principal, GrantOperation.MEMORY_WRITE, item.scope_id)
    return item


@router.post(
    "",
    status_code=201,
    response_model=MemoryReply,
    openapi_extra={
        **_WRITE,
        "x-mantle-idempotent": True,
        "x-mantle-grant": GrantOperation.MEMORY_WRITE.value,
    },
    responses=_ERRORS,
)
async def remember(
    body: RememberBody,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
    idem: IdempotentRequest,
) -> Response:
    await authorize_scope(request, principal, GrantOperation.MEMORY_WRITE, body.scope)
    root = body.scope.partition("/")[0]
    if root.startswith("group:"):
        _fail(MemoryForbidden())
    _manage_access(principal, body, root == f"user:{principal.user_id}")
    tenant = principal.tenant()
    ids: IdSource = request.app.state.memory_ids
    now = _now(request)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        trust, provenance = principal.content_source()
        draft = MemoryDraft(
            ids(),
            body.scope,
            body.kind,
            body.content,
            body.summary or None,
            body.importance,
            trust=trust,
            provenance=provenance,
            valid_until=body.valid_until,
            sensitivity=body.sensitivity,
            readers=body.readers.selection() if body.readers else None,
        )
        try:
            item = await store.remember(tenant, draft, now, work=work)
        except (MemoryNotFound, MemoryForbidden, InvalidMemory) as error:
            _fail(error)
        return WriteResponse(201, _reply(item, principal.user_id).model_dump(mode="json"))

    return await idem.execute(tenant, body.model_dump(mode="json"), create)


@router.post("/recall", openapi_extra=_PAT_READ, responses=_ERRORS)
async def recall(
    body: RecallBody,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> list[RecallHit]:
    response.headers["Cache-Control"] = "no-store"
    for scope in body.scopes:
        await _authorize_read(request, principal, scope, descendants=body.descendants)
    query = RecallQuery(
        tuple(body.scopes),
        body.query,
        kinds=tuple(body.kinds),
        descendants=body.descendants,
        limit=body.limit,
        bot_id=body.bot_id or _reader(principal),
    )
    tenant = principal.tenant()
    if body.bot_id is not None:
        if _reader(principal) is not None:
            _fail(MemoryForbidden())
        db = await identity_database(request)
        bot = await PostgresBotStore(db, PostgresEventLog(db, request.app.state.memory_clock)).get(
            tenant, body.bot_id
        )
        if bot is None or bot.status != "active":
            _fail(MemoryNotFound())
        spaces = PostgresWorkspaceStore(db)
        for scope in query.scopes:
            if (
                evaluate(
                    bot,
                    ActionRequest(
                        bot.id,
                        None,
                        "read",
                        scope,
                        read_roots=(
                            (scope, query.descendants and scope != f"user:{tenant.user_id}"),
                        ),
                    ),
                    _now(request),
                ).result
                != "allow"
            ):
                _fail(MemoryNotFound())
            settings = await spaces.settings_for_bot(tenant, bot.id, scope)
            boundary = KnowledgeBoundary(
                tenant.user_id,
                bot.scope_id,
                tuple(bot.projects),
                memory_roots=read_roots(tenant, bot, settings),
            )
            try:
                query = bounded_recall(query, boundary)
            except MemoryNotFound as error:
                _fail(error)
    if request.app.state.embedding_model is not None:
        vector = await query_embedding(await model_router(request), tenant, query.text)
        query = replace(query, embedding=vector)
    hits = await store.recall(tenant, query, _now(request))
    hit_scopes = {hit.item.scope_id for hit in hits}
    await _audit_read(
        request,
        principal,
        scope_id=next(iter(hit_scopes)) if len(hit_scopes) == 1 else None,
        count=len(hits),
    )
    return [
        RecallHit(memory=_reply(h.item, principal.user_id), score=h.score, parts=h.parts)
        for h in hits
    ]


@router.get("", openapi_extra=_PAT_READ, responses=_ERRORS)
async def list_memory(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
    scope: Annotated[str, Query(min_length=3, max_length=1024)],
    kind: Annotated[list[MemoryKind] | None, Query(max_length=8)] = None,
    status: Literal["active", "superseded", "archived"] = "active",
    tier: MemoryTier | None = None,
    q: Annotated[str, Query(max_length=200)] = "",
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> MemoryPage:
    response.headers["Cache-Control"] = "no-store"
    await authorize_scope(request, principal, GrantOperation.MEMORY_RECALL, scope)
    try:
        rows = await store.list_items(
            principal.tenant(),
            scope,
            kinds=tuple(kind or ()),
            bot_id=_reader(principal),
            status=status,
            tier=tier,
            text=q.strip(),
            before=None if cursor is None else _before(cursor),
            limit=limit + 1,
        )
    except (MemoryNotFound, InvalidMemory) as error:
        _fail(error)
    return MemoryPage(
        items=[_reply(item, principal.user_id) for item in rows[:limit]],
        next_cursor=_cursor(rows[limit - 1]) if len(rows) > limit else None,
    )


@router.post("/browse", openapi_extra=_READ, responses=_ERRORS)
async def browse_memory(
    body: BrowseBody,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: StoreDependency,
) -> MemoryPage:
    if not request.app.state.local_background_models:
        _fail(MemoryNotFound())
    response.headers["Cache-Control"] = "no-store"
    try:
        now = _now(request)
        filters = MemoryBrowse(
            at=now,
            text=body.text,
            status=body.status,
            kind=body.kind,
            tier=body.tier,
            scope=body.scope,
            since=now - timedelta(days=7) if body.weekly else None,
            before=None if body.cursor is None else _before(body.cursor),
            limit=body.limit + 1,
        )
        rows = await store.browse(principal.tenant(), filters)
        rows = [
            replace(item, status=body.status) if item.status != body.status else item
            for item in rows
        ]
    except (InvalidMemory, MemoryNotFound) as error:
        _fail(error)
    return MemoryPage(
        items=[_reply(item, principal.user_id) for item in rows[: body.limit]],
        next_cursor=_cursor(rows[body.limit - 1]) if len(rows) > body.limit else None,
    )


@router.get("/questions", openapi_extra=_READ, responses=_ERRORS)
async def list_memory_questions(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    limit: Annotated[int, Query(ge=1, le=50)] = 30,
) -> tuple[MemoryQuestion, ...]:
    if not request.app.state.local_background_models:
        _fail(MemoryNotFound())
    store = memory_writer_store(request.app, await identity_database(request))
    response.headers["Cache-Control"] = "no-store"
    return await store.questions(principal.tenant(), _now(request), limit)


@router.post("/questions/{question_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def answer_memory_question(
    question_id: UUID,
    body: AnswerMemoryQuestion,
    request: Request,
    principal: BrowserPrincipal,
) -> Response:
    if not request.app.state.local_background_models:
        _fail(MemoryNotFound())
    store = memory_writer_store(request.app, await identity_database(request))
    answered = await store.answer(principal.tenant(), question_id, body.answer, _now(request))
    if answered == "not_found":
        _fail(MemoryNotFound())
    if answered == "conflict":
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "This memory question is no longer open", status_code=409
        )
    return Response(status_code=204)


@router.post("/lineage/{lineage_id}/undo", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def undo_memory_change(
    lineage_id: UUID,
    request: Request,
    principal: BrowserPrincipal,
    target: UndoTarget = "change",
) -> Response:
    if not request.app.state.local_background_models:
        _fail(MemoryNotFound())
    store = memory_writer_store(request.app, await identity_database(request))
    result = await store.undo(principal.tenant(), lineage_id, _now(request), target=target)
    if result == "not_found":
        _fail(MemoryNotFound())
    if result == "conflict":
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The memory has changed since this revision", status_code=409
        )
    return Response(status_code=204)


class AccessPage(MemoryPage):
    grants: list[MemoryGrant]


@router.get("/access", openapi_extra=_READ, responses=_ERRORS)
async def access_page(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: StoreDependency,
    workspace: Annotated[str | None, Query(min_length=1, max_length=48)] = None,
    bot_id: UUID | None = None,
    q: Annotated[str, Query(max_length=200)] = "",
    kind: MemoryKind | None = None,
    tier: MemoryTier | None = None,
    status: Literal["active", "archived"] = "active",
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> AccessPage:
    """Owner controls stay available even with background extraction disabled."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    now = _now(request)
    roots = None
    if workspace is not None:
        db = await identity_database(request)
        spaces = await PostgresWorkspaceStore(db).list_workspaces(tenant)
        row = next((s for s in spaces if workspace in (s.key, str(s.id))), None)
        if row is None:
            _fail(MemoryNotFound())
        members = {b.bot_id for b in row.bots}
        bots = await PostgresBotStore(
            db, PostgresEventLog(db, request.app.state.memory_clock)
        ).list_bots(tenant)
        roots = (row.scope_id, *(b.scope_id for b in bots if b.id in members))
    private_scope = None
    if bot_id is not None:
        db = await identity_database(request)
        bot = await PostgresBotStore(db, PostgresEventLog(db, request.app.state.memory_clock)).get(
            tenant, bot_id
        )
        if (
            bot is None
            or bot.id != bot_id
            or bot.scope_id != bot_scope(tenant.user_id, bot.slug)
            or (roots is not None and bot.scope_id not in roots)
        ):
            _fail(MemoryNotFound())
        private_scope = bot.scope_id
        roots = (private_scope,)
    try:
        rows = await store.browse(
            tenant,
            MemoryBrowse(
                at=now,
                roots=roots,
                scope=private_scope,
                text=q.strip(),
                kind=kind,
                tier=tier,
                status=status,
                before=_before(cursor) if cursor else None,
                limit=limit + 1,
            ),
        )
    except (InvalidMemory, MemoryNotFound) as error:
        _fail(error)
    grants = await (await _grant_store(request)).grants(tenant, now, roots=roots)
    if private_scope is not None:
        # A profile's private page must not disclose grants on descendants or other pages.
        visible = {row.id for row in rows[:limit]}
        grants = tuple(g for g in grants if g.memory_id in visible)
    return AccessPage(
        items=[_reply(r, principal.user_id) for r in rows[:limit]],
        next_cursor=_cursor(rows[limit - 1]) if len(rows) > limit else None,
        grants=list(grants),
    )


class SensitiveDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_id: UUID
    mode: Decision
    run_id: UUID | None = None
    version: int | None = Field(default=None, ge=1)


async def _grant_store(request: Request) -> PostgresMemoryGrantStore:
    return PostgresMemoryGrantStore(
        await identity_database(request),
        request.app.state.memory_clock,
        request.app.state.memory_ids,
    )


async def _require_owner(store: PostgresMemoryStore, principal: Principal, memory_id: UUID) -> None:
    item = await store.get(principal.tenant(), memory_id)
    if item is None or item.owner != Owner.user(principal.user_id):
        _fail(MemoryNotFound())


@router.get("/sensitive-grants", openapi_extra=_READ, responses=_ERRORS)
async def sensitive_grants(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: StoreDependency,
    memory_id: UUID | None = None,
) -> list[MemoryGrant]:
    if memory_id is not None:
        await _require_owner(store, principal, memory_id)
    response.headers["Cache-Control"] = "no-store"
    grants = await _grant_store(request)
    return list(await grants.grants(principal.tenant(), _now(request), memory_id=memory_id))


@router.post(
    "/{memory_id}/sensitive-grants", openapi_extra=_WRITE, responses=_ERRORS, status_code=204
)
async def sensitive_decision(
    request: Request,
    principal: BrowserPrincipal,
    store: StoreDependency,
    memory_id: UUID,
    body: SensitiveDecision,
) -> Response:
    if body.mode == "always":
        await _require_owner(store, principal, memory_id)
        await require_step_up(request, principal)
    try:
        await decide_sensitive(
            await _grant_store(request),
            principal.tenant(),
            memory_id,
            body.bot_id,
            body.mode,
            _now(request),
            stepped=body.mode == "always",
            run_id=body.run_id,
            version=body.version,
        )
    except (InvalidMemory, MemoryNotFound, MemoryConflict, MemoryForbidden) as error:
        _fail(error)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/{memory_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_memory(
    memory_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
    include_deleted: bool = False,
) -> MemoryDetail:
    response.headers["Cache-Control"] = "no-store"
    show_lineage = (
        principal.kind is PrincipalKind.SESSION and request.app.state.local_background_models
    )
    item = await store.get(
        principal.tenant(),
        memory_id,
        include_deleted=include_deleted and show_lineage,
        bot_id=_reader(principal),
    )
    if item is None:
        await _audit_read(request, principal, denied=ErrorCode.NOT_FOUND)
        _fail(MemoryNotFound())
    await _authorize_read(request, principal, item.scope_id)
    trail: tuple[LineageEntry, ...] = ()
    latest_use = None
    if show_lineage:
        database = await identity_database(request)
        writer = memory_writer_store(request.app, database)
        trail = await writer.lineage(principal.tenant(), item.id)
        latest_use = await PostgresContextTraceStore(database).latest_use(
            principal.tenant(), item.id, _now(request)
        )
    if (
        show_lineage
        and item.status == "active"
        and item.valid_until
        and item.valid_until <= _now(request)
    ):
        item = replace(item, status="expired")
    await _audit_read(request, principal, memory_id=item.id, scope_id=item.scope_id, count=1)
    return MemoryDetail(
        **_reply(item, principal.user_id).model_dump(), lineage=trail, latest_use=latest_use
    )


@router.patch("/{memory_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_memory(
    memory_id: UUID,
    body: UpdateBody,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> MemoryReply:
    prior = await _changeable(request, principal, store, memory_id)
    if prior.owner.kind == "group":
        _fail(MemoryForbidden())
    if prior.version != body.version:
        _fail(MemoryConflict(prior.version))
    _manage_access(principal, body, prior.owner == Owner.user(principal.user_id))
    changes = MemoryChanges(
        body.content,
        body.summary,
        body.kind,
        body.importance,
        body.valid_until,
        principal.content_source()
        if body.content is not None or body.summary is not None
        else None,
        sensitivity=body.sensitivity,
        readers=body.readers.selection() if body.readers else None,
        reset_readers="readers" in body.model_fields_set and body.readers is None,
    )
    try:
        item = await store.update(
            principal.tenant(), memory_id, changes, body.version, _now(request)
        )
    except (MemoryNotFound, MemoryForbidden, MemoryConflict, InvalidMemory) as error:
        _fail(error)
    return _reply(item, principal.user_id)


@router.post("/{memory_id}/retract", openapi_extra=_WRITE, responses=_ERRORS)
@router.delete("/{memory_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def retract_memory(
    memory_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> MemoryReply:
    prior = await _changeable(request, principal, store, memory_id)
    if version is not None and version != prior.version:
        _fail(MemoryConflict(prior.version))
    try:
        item = await store.retract(
            principal.tenant(), memory_id, _now(request), expected_version=prior.version
        )
    except (MemoryNotFound, MemoryForbidden, MemoryConflict) as error:
        _fail(error)
    return _reply(item, principal.user_id)


@router.post("/{memory_id}/feedback", openapi_extra=_WRITE, responses=_ERRORS)
async def memory_feedback(
    memory_id: UUID,
    body: FeedbackBody,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> MemoryReply:
    prior = await _changeable(request, principal, store, memory_id)
    if body.version is not None and body.version != prior.version:
        _fail(MemoryConflict(prior.version))
    try:
        item = await store.feedback(
            principal.tenant(),
            memory_id,
            body.signal,
            _now(request),
            expected_version=prior.version,
        )
    except (MemoryNotFound, MemoryForbidden, MemoryConflict) as error:
        _fail(error)
    return _reply(item, principal.user_id)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.memory_clock = clock
    app.state.memory_ids = ids
    app.include_router(router)
