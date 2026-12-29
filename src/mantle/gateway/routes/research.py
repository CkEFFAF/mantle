"""Research workbench over HTTP (m32 §3.2; R-01): ideas, variants, repos, links, refs.

Browser sessions only, except ``/resolve`` which SDK tokens with ``experiments.read`` may call
(more conservative than the dedicated ``research.*`` grants m32 proposes).
"""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation, covers
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.research.archive import Archive, Tree
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_protocol import (
    ANALYSIS_RULE,
    BRIEF,
    IdeaStatus,
    InvalidResearch,
    Link,
    Repo,
    ResearchConflict,
    ResearchInUse,
    ResearchNotFound,
    Variant,
    VariantStatus,
    analysis_gaps,
    summary_gaps,
)

from ..authentication import (
    BrowserPrincipal,
    CurrentPrincipal,
    authorize_scope,
    identity_database,
    require_grant,
)

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


def check_scope_owner(principal: Principal, scope: str | None) -> None:
    """Hide foreign owner roots before reads or writes, including empty result sets."""
    if scope is None:
        return
    root = scope.partition("/")[0]
    if not root.startswith("user:"):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid scope", status_code=422)
    try:
        owner = UUID(root.removeprefix("user:"))
    except ValueError:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid scope", status_code=422) from None
    if owner != principal.user_id:
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404)


def keep_brief(principal: Principal, body: BaseModel) -> None:
    """What a token writes is short and cites what is on record elsewhere (0023 §2)."""
    if principal.kind is PrincipalKind.SESSION:
        return
    for name, most in BRIEF.items():
        if name in body.model_fields_set and len(getattr(body, name) or "") > most:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                f"{name} is too long: at most {most} characters. Put the details in a finding or "
                "document and refer to it, such as [[F-01]] or [[D-04]].",
                status_code=422,
            )
    given = body.model_fields_set
    gaps = summary_gaps(getattr(body, "result_summary", None) or "")
    if "analysis" in given and getattr(body, "analysis", None):
        gaps += analysis_gaps(body.analysis)  # type: ignore[attr-defined]
    if gaps:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            f"还要改：{'；'.join(gaps)}。\n{ANALYSIS_RULE}",
            status_code=422,
        )


async def authorize_research_project(
    request: Request, principal: Principal, operation: GrantOperation, scope: str | None
) -> None:
    check_scope_owner(principal, scope)
    # Older SDK tokens have an exact personal-root grant representing account-wide
    # research access. Prefer the project's grant when given, including its approval policy.
    root = f"user:{principal.user_id}"
    scope = scope or root
    if (
        principal.kind is PrincipalKind.PAT
        and not any(covers(grant, scope, operation, None) for grant in principal.grants)
        and any(
            grant.scope_pattern == root and covers(grant, root, operation, None)
            for grant in principal.grants
        )
    ):
        scope = root
    await authorize_scope(request, principal, operation, scope)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VariantReply(_Body):
    id: UUID
    idea_id: UUID
    slug: str
    title: str
    parent_id: UUID | None
    change_summary: str
    config: dict[str, Any]
    code_refs: list[dict[str, Any]]
    status: VariantStatus
    result_summary: str
    key_metric: dict[str, Any] | None
    created_by: dict[str, Any]
    version: int
    created_at: datetime | None


class IdeaReply(_Body):
    id: UUID
    scope_id: str
    slug: str
    title: str
    origin: str
    status: IdeaStatus
    tags: list[str]
    conclusion: str
    created_by: dict[str, Any]
    version: int
    created_at: datetime | None
    updated_at: datetime | None
    variants: list[VariantReply] = Field(default_factory=list)
    archived: int = 0


class LinkReply(_Body):
    id: UUID
    src_kind: str
    src_id: UUID
    dst_kind: str
    dst_id: UUID | None
    dst_key: str | None
    rel: str
    origin: str
    created_at: datetime | None


class BacklinksReply(_Body):
    groups: dict[str, list[LinkReply]]
    totals: dict[str, int]


class IdeaDetail(IdeaReply):
    backlinks: BacklinksReply
    outgoing: list[LinkReply]


class IdeaBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    slug: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=120)
    origin: str = Field(default="", max_length=8000)
    tags: list[str] = Field(default_factory=list, max_length=16)
    source_kind: str | None = None
    source_id: UUID | None = None


class IdeaPatch(_Body):
    version: int = Field(ge=1)
    slug: str | None = Field(default=None, min_length=1, max_length=48)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    origin: str | None = Field(default=None, max_length=8000)
    status: IdeaStatus | None = None
    tags: list[str] | None = Field(default=None, max_length=16)
    conclusion: str | None = Field(default=None, max_length=8000)


class VariantBody(_Body):
    idea_id: UUID
    slug: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=120)
    parent_id: UUID | None = None
    change_summary: str = Field(default="", max_length=2000)
    config: dict[str, Any] | None = None
    code_refs: list[dict[str, Any]] | None = Field(default=None, max_length=32)


class VariantPatch(_Body):
    version: int = Field(ge=1)
    slug: str | None = Field(default=None, min_length=1, max_length=48)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    parent_id: UUID | None = None
    clear_parent: bool = False
    change_summary: str | None = Field(default=None, max_length=2000)
    config: dict[str, Any] | None = None
    code_refs: list[dict[str, Any]] | None = Field(default=None, max_length=32)
    status: VariantStatus | None = None
    result_summary: str | None = Field(default=None, max_length=4000)
    key_metric: dict[str, Any] | None = None


class RepoReply(_Body):
    id: UUID
    scope_id: str
    name: str
    device_id: UUID | None
    path: str
    remote_url: str | None
    version: int


class RepoBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    name: str = Field(min_length=1, max_length=120)
    device_id: UUID | None = None
    path: str = Field(min_length=1, max_length=1024)
    remote_url: str | None = Field(default=None, max_length=500)


class RepoPatch(_Body):
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    device_id: UUID | None = None
    path: str | None = Field(default=None, min_length=1, max_length=1024)
    remote_url: str | None = Field(default=None, max_length=500)


class LinkBody(_Body):
    src_kind: str = Field(max_length=20)
    src_id: UUID
    dst_kind: str = Field(max_length=20)
    dst_id: UUID | None = None
    dst_key: str | None = Field(default=None, max_length=400)
    rel: Literal[
        "source",
        "evidence",
        "derived_from",
        "uses_code",
        "baseline_of",
        "resolves",
        "embeds",
        "mentions",
    ]


class ResolveReply(_Body):
    idea_id: UUID
    variant_id: UUID | None
    config: dict[str, Any] | None


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, ResearchConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed since it was read, or already exists",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, ResearchInUse):
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "Something still depends on it",
            status_code=409,
            details={"reason": str(error)},
        ) from None
    if isinstance(error, InvalidResearch):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (ResearchNotFound, ResearchConflict, ResearchInUse, InvalidResearch)


async def archive(request: Request) -> Archive:
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    ids: IdSource = request.app.state.research_ids
    return Archive(PostgresResearchStore(database, log), ids, clock.now)


Service = Annotated[Archive, Depends(archive)]


def _variant(v: Variant) -> VariantReply:
    return VariantReply(
        id=v.id,
        idea_id=v.idea_id,
        slug=v.slug,
        title=v.title,
        parent_id=v.parent_id,
        change_summary=v.change_summary,
        config=dict(v.config),
        code_refs=[dict(r) for r in v.code_refs],
        status=v.status,
        result_summary=v.result_summary,
        key_metric=dict(v.key_metric) if v.key_metric is not None else None,
        created_by=dict(v.created_by),
        version=v.version,
        created_at=v.created_at,
    )


def _idea(tree: Tree) -> IdeaReply:
    i = tree.idea
    return IdeaReply(
        id=i.id,
        scope_id=i.scope_id,
        slug=i.slug,
        title=i.title,
        origin=i.origin,
        status=i.status,
        tags=list(i.tags),
        conclusion=i.conclusion,
        created_by=dict(i.created_by),
        version=i.version,
        created_at=i.created_at,
        updated_at=i.updated_at,
        variants=[_variant(v) for v in tree.variants],
        archived=tree.archived,
    )


def _link(link: Link) -> LinkReply:
    return LinkReply(
        id=link.id,
        src_kind=link.src_kind,
        src_id=link.src_id,
        dst_kind=link.dst_kind,
        dst_id=link.dst_id,
        dst_key=link.dst_key,
        rel=link.rel,
        origin=link.origin,
        created_at=link.created_at,
    )


def _repo(r: Repo) -> RepoReply:
    return RepoReply(
        id=r.id,
        scope_id=r.scope_id,
        name=r.name,
        device_id=r.device_id,
        path=r.path,
        remote_url=r.remote_url,
        version=r.version,
    )


@router.get("/ideas", openapi_extra=_READ, responses=_ERRORS)
async def list_ideas(
    request: Request,
    response: Response,
    principal: SdkReader,
    service: Service,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: IdeaStatus | None = None,
    archived: bool = False,
) -> list[IdeaReply]:
    """Side jobs used long ago are left out and counted; ``archived=true`` lists them too."""
    from .research_sync import reconcile_runs

    check_scope_owner(principal, scope)
    await reconcile_runs(request, principal.tenant())
    response.headers["Cache-Control"] = "no-store"
    trees = await service.tree(principal.tenant(), scope, q=q, status=status, archived=archived)
    return [_idea(t) for t in trees]


@router.post("/ideas", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_idea(body: IdeaBody, principal: SdkWriter, service: Service) -> IdeaReply:
    check_scope_owner(principal, body.scope)
    keep_brief(principal, body)
    source = (body.source_kind, body.source_id) if body.source_kind and body.source_id else None
    try:
        idea = await service.create_idea(
            principal.tenant(),
            body.scope,
            body.slug,
            body.title,
            origin=body.origin,
            tags=tuple(body.tags),
            source=source,
        )
    except _HANDLED as error:
        _fail(error)
    return _idea(Tree(idea, []))


@router.get("/ideas/{idea_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_idea(
    idea_id: UUID, response: Response, principal: SdkReader, service: Service
) -> IdeaDetail:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        idea = await service.store.get_idea(ctx, idea_id)
        variants = await service.store.variants(ctx, idea_id)
        back = await service.backlinks(ctx, dst_id=idea_id)
        outgoing = await service.store.links(ctx, src_id=idea_id)
        archived = await service.left_out(ctx, idea, variants)
    except _HANDLED as error:
        _fail(error)
    base = _idea(Tree(idea, variants, archived)).model_dump()
    return IdeaDetail(
        **base,
        backlinks=BacklinksReply(
            groups={k: [_link(x) for x in v] for k, v in back.groups.items()}, totals=back.totals
        ),
        outgoing=[_link(x) for x in outgoing],
    )


@router.patch("/ideas/{idea_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_idea(
    idea_id: UUID, body: IdeaPatch, principal: SdkWriter, service: Service
) -> IdeaReply:
    keep_brief(principal, body)
    ctx = principal.tenant()
    try:
        idea = await service.store.get_idea(ctx, idea_id)
        changes = body.model_dump(exclude_unset=True, exclude={"version"})
        if "tags" in changes:
            changes["tags"] = tuple(changes["tags"])
        saved = await service.update_idea(ctx, replace(idea, **changes), body.version)
        variants = await service.store.variants(ctx, idea_id)
        archived = await service.left_out(ctx, saved, variants)
    except _HANDLED as error:
        _fail(error)
    return _idea(Tree(saved, variants, archived))


@router.delete("/ideas/{idea_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_idea(
    idea_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> Response:
    """With its variants and notes. The runs stay. Only you can do this, not a bot."""
    try:
        await service.store.delete_idea(principal.tenant(), idea_id, version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post("/variants", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_variant(body: VariantBody, principal: SdkWriter, service: Service) -> VariantReply:
    keep_brief(principal, body)
    try:
        variant = await service.derive(
            principal.tenant(),
            body.idea_id,
            body.slug,
            body.title,
            parent_id=body.parent_id,
            change_summary=body.change_summary,
            config=body.config,
            code_refs=tuple(body.code_refs) if body.code_refs is not None else None,
        )
    except _HANDLED as error:
        _fail(error)
    return _variant(variant)


@router.get("/variants/{variant_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_variant(
    request: Request,
    variant_id: UUID,
    response: Response,
    principal: CurrentPrincipal,
    service: Service,
) -> VariantReply:
    from .research_sync import reconcile_runs

    response.headers["Cache-Control"] = "no-store"
    try:
        ctx = principal.tenant()
        variant = await service.store.get_variant(ctx, variant_id)
        idea = await service.store.get_idea(ctx, variant.idea_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_READ, idea.scope_id
        )
        await reconcile_runs(request, ctx)
        return _variant(await service.store.get_variant(ctx, variant_id))
    except _HANDLED as error:
        _fail(error)


@router.patch("/variants/{variant_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_variant(
    request: Request,
    variant_id: UUID,
    body: VariantPatch,
    principal: CurrentPrincipal,
    service: Service,
) -> VariantReply:
    keep_brief(principal, body)
    ctx = principal.tenant()
    try:
        variant = await service.store.get_variant(ctx, variant_id)
        idea = await service.store.get_idea(ctx, variant.idea_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_WRITE, idea.scope_id
        )
        changes = body.model_dump(exclude_unset=True, exclude={"version", "clear_parent"})
        if "code_refs" in changes:
            changes["code_refs"] = tuple(changes["code_refs"])
        if body.clear_parent:
            changes["parent_id"] = None
        saved = await service.update_variant(ctx, replace(variant, **changes), body.version)
    except _HANDLED as error:
        _fail(error)
    return _variant(saved)


@router.delete("/variants/{variant_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_variant(
    variant_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> Response:
    """Its runs stay without a record. Variants derived from it stay too."""
    try:
        await service.store.delete_variant(principal.tenant(), variant_id, version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/resolve", openapi_extra=_READ, responses=_ERRORS)
async def resolve(
    request: Request,
    principal: CurrentPrincipal,
    service: Service,
    ref: Annotated[str, Query(min_length=1, max_length=120)],
    scope: Annotated[str | None, Query(max_length=1024)] = None,
) -> ResolveReply:
    await authorize_research_project(request, principal, GrantOperation.EXPERIMENTS_READ, scope)
    try:
        idea, variant = await service.resolve(principal.tenant(), ref, scope)
    except _HANDLED as error:
        _fail(error)
    return ResolveReply(
        idea_id=idea.id,
        variant_id=variant.id if variant else None,
        config=dict(variant.config) if variant else None,
    )


@router.get("/repos", openapi_extra=_READ, responses=_ERRORS)
async def list_repos(
    request: Request,
    principal: CurrentPrincipal,
    service: Service,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
) -> list[RepoReply]:
    await authorize_research_project(request, principal, GrantOperation.EXPERIMENTS_READ, scope)
    return [_repo(r) for r in await service.store.repos(principal.tenant(), scope)]


@router.post("/repos", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_repo(body: RepoBody, principal: SdkWriter, service: Service) -> RepoReply:
    check_scope_owner(principal, body.scope)
    from mantle.substrate.research_protocol import check_scope

    ctx = principal.tenant()
    try:
        check_scope(ctx, body.scope)
        repo = await service.store.save_repo(
            ctx,
            Repo(
                service.new_id(), body.scope, body.name, body.device_id, body.path, body.remote_url
            ),
            service.now(),
        )
    except _HANDLED as error:
        _fail(error)
    return _repo(repo)


@router.patch("/repos/{repo_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_repo(
    repo_id: UUID, body: RepoPatch, principal: SdkWriter, service: Service
) -> RepoReply:
    ctx = principal.tenant()
    try:
        found = [r for r in await service.store.repos(ctx) if r.id == repo_id]
        if not found:
            raise ResearchNotFound
        changes = body.model_dump(exclude_unset=True, exclude={"version"})
        repo = await service.store.save_repo(
            ctx, replace(found[0], **changes), service.now(), expected=body.version
        )
    except _HANDLED as error:
        _fail(error)
    return _repo(repo)


@router.get("/links/backlinks", openapi_extra=_READ, responses=_ERRORS)
async def backlinks(
    principal: SdkReader,
    service: Service,
    id: UUID | None = None,
    key: Annotated[str | None, Query(max_length=400)] = None,
) -> BacklinksReply:
    try:
        back = await service.backlinks(principal.tenant(), dst_id=id, dst_key=key)
    except _HANDLED as error:
        _fail(error)
    return BacklinksReply(
        groups={k: [_link(x) for x in v] for k, v in back.groups.items()}, totals=back.totals
    )


@router.post("/links", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_link(body: LinkBody, principal: SdkWriter, service: Service) -> LinkReply:
    try:
        link = await service.link(
            principal.tenant(),
            body.src_kind,
            body.src_id,
            body.dst_kind,
            body.rel,
            dst_id=body.dst_id,
            dst_key=body.dst_key,
        )
    except _HANDLED as error:
        _fail(error)
    return _link(link)


@router.delete("/links/{link_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_link(link_id: UUID, principal: SdkWriter, service: Service) -> Response:
    try:
        await service.unlink(principal.tenant(), link_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


async def audit_actor(request: Request, principal: CurrentPrincipal) -> AsyncIterator[None]:
    kind: Literal["user", "sdk"] = "user" if principal.kind is PrincipalKind.SESSION else "sdk"
    with research_actor(request.app.state.research_clock, kind):
        yield


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.research_clock = clock
    app.state.research_ids = ids

    def include(routes: APIRouter) -> None:
        app.include_router(routes, dependencies=[Depends(audit_actor)])

    include(router)
    from .research_runs import router as runs_router

    include(runs_router)
    from .research_automation import router as automation_router

    include(automation_router)
    from .research_events import router as events_router

    include(events_router)
    from .research_findings import router as findings_router

    include(findings_router)
    from .research_queue import router as queue_router

    include(queue_router)
    from .research_rules import router as rules_router

    include(rules_router)
    from .research_auto import router as auto_router

    include(auto_router)
    from .research_boards import router as boards_router

    include(boards_router)
    from .research_reports import router as reports_router

    include(reports_router)
    from .research_weekly import router as weekly_router

    include(weekly_router)
    from .research_audit import router as audit_router

    include(audit_router)
    from .research_candidates import router as candidates_router

    include(candidates_router)
    from .research_reminders import router as reminders_router

    include(reminders_router)
    from .research_lookup import router as lookup_router

    include(lookup_router)
    from .research_refs import router as refs_router

    include(refs_router)
    from .research_records import router as records_router

    include(records_router)
    from .research_code import router as code_router

    include(code_router)
    from .research_results import router as results_router

    include(results_router)
