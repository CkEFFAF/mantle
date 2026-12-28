"""Findings, claims, baselines and test evaluations over HTTP (m32 §3.2; R-07, R-03).

Approving or rejecting a test evaluation needs a browser session with a recent step-up, whatever
the permission mode (m32 §4.3). The SDK writes the result once (``experiments.write``).
"""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.research.archive import Archive
from mantle.research.findings import Findings
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import (
    MAX_METRICS,
    Baseline,
    BaselineSource,
    CheckpointRule,
    Claim,
    ClaimStatus,
    EvalState,
    Finding,
    FindingConflict,
    FindingKind,
    FindingNotFound,
    FindingStatus,
    InvalidFinding,
    TestEval,
)
from mantle.substrate.research_protocol import InvalidResearch, ResearchConflict, ResearchNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database, require_grant
from .research import check_scope_owner

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden or step-up required"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "Changed, exists or wrong state"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindingReply(_Body):
    id: UUID
    scope_id: str
    code: str
    kind: FindingKind
    title: str
    body: str
    status: FindingStatus
    created_by: dict[str, Any]
    version: int
    created_at: datetime | None
    updated_at: datetime | None


class EvidenceRef(_Body):
    kind: Literal["variant", "run"]
    id: UUID


class FindingBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    kind: FindingKind
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=20000)
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=20)


class FindingPatch(_Body):
    version: int = Field(ge=1)
    kind: FindingKind | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=20000)
    status: FindingStatus | None = None


class IdeaFromFinding(_Body):
    slug: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=120)


class ClaimReply(_Body):
    id: UUID
    scope_id: str
    code: str
    paper_kind: str
    paper_id: str
    anchor: str
    statement: str
    status: ClaimStatus
    note: str
    version: int
    updated_at: datetime | None


class ClaimBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    paper_kind: Literal["record", "library"]
    paper_id: str = Field(min_length=1, max_length=200)
    anchor: str = Field(default="", max_length=200)
    statement: str = Field(min_length=1, max_length=1000)


class ClaimPatch(_Body):
    version: int = Field(ge=1)
    status: ClaimStatus
    note: str = Field(default="", max_length=4000)


class BaselineReply(_Body):
    id: UUID
    scope_id: str
    code: str
    method: str
    source: BaselineSource
    split: str
    eval_set: str
    checkpoint_rule: CheckpointRule
    step: int | None
    metrics: dict[str, Any]
    citation: str
    run_id: UUID | None
    test_eval_id: UUID | None
    registered_by: dict[str, Any]
    version: int
    updated_at: datetime | None


class BaselineBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    method: str = Field(min_length=1, max_length=120)
    source: BaselineSource
    split: str = Field(default="", max_length=120)
    eval_set: Literal["val", "test"] = "val"
    checkpoint_rule: CheckpointRule = "final"
    step: int | None = Field(default=None, ge=0)
    metrics: dict[str, float] = Field(default_factory=dict, max_length=MAX_METRICS)
    """Reported numbers, or for reproduced the metric names to read."""
    citation: str = Field(default="", max_length=500)
    run_id: UUID | None = None
    test_eval_id: UUID | None = None


class BaselinePatch(_Body):
    version: int = Field(ge=1)
    method: str | None = Field(default=None, min_length=1, max_length=120)
    split: str | None = Field(default=None, max_length=120)
    citation: str | None = Field(default=None, max_length=500)
    metrics: dict[str, float] | None = Field(default=None, max_length=MAX_METRICS)
    """Only for reported baselines."""


class TestEvalReply(_Body):
    id: UUID
    variant_id: UUID
    run_id: UUID
    checkpoint: dict[str, Any]
    state: EvalState
    split_hash: str
    metrics: dict[str, Any]
    requested_by: dict[str, Any]
    decided_at: datetime | None
    executed_at: datetime | None
    superseded_by: UUID | None
    supersede_reason: str
    version: int
    created_at: datetime | None


class TestEvalBody(_Body):
    run_id: UUID
    checkpoint: dict[str, Any]
    supersede_reason: str = Field(default="", max_length=1000)


class DecisionBody(_Body):
    version: int = Field(ge=1)
    approve: bool


class ResultBody(_Body):
    metrics: dict[str, float] = Field(min_length=1, max_length=MAX_METRICS)
    split_hash: str = Field(default="", max_length=100)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, FindingConflict):
        code = (
            ErrorCode.VERSION_CONFLICT
            if error.reason == "version_conflict"
            else ErrorCode.STATE_CONFLICT
        )
        raise MantleError(
            code,
            "The item changed, already exists or is in the wrong state",
            status_code=409,
            details={"reason": error.reason, "current_version": error.current},
        ) from None
    if isinstance(error, ResearchConflict):
        raise MantleError(ErrorCode.VERSION_CONFLICT, "The item changed", status_code=409) from None
    if isinstance(error, InvalidFinding | InvalidResearch):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (
    FindingNotFound,
    FindingConflict,
    InvalidFinding,
    ResearchNotFound,
    ResearchConflict,
    InvalidResearch,
)


async def findings(request: Request) -> Findings:
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    ids: IdSource = request.app.state.research_ids
    return Findings(
        PostgresFindingStore(database, log),
        Archive(PostgresResearchStore(database, log), ids, clock.now),
        PostgresRunInfoStore(database, log),
        PostgresExperimentStore(database),
        ids,
        clock.now,
    )


Service = Annotated[Findings, Depends(findings)]


def _f(x: Finding) -> FindingReply:
    return FindingReply(
        id=x.id,
        scope_id=x.scope_id,
        code=x.code,
        kind=x.kind,
        title=x.title,
        body=x.body,
        status=x.status,
        created_by=dict(x.created_by),
        version=x.version,
        created_at=x.created_at,
        updated_at=x.updated_at,
    )


def _c(x: Claim) -> ClaimReply:
    return ClaimReply(
        id=x.id,
        scope_id=x.scope_id,
        code=x.code,
        paper_kind=x.paper_kind,
        paper_id=x.paper_id,
        anchor=x.anchor,
        statement=x.statement,
        status=x.status,
        note=x.note,
        version=x.version,
        updated_at=x.updated_at,
    )


def _b(x: Baseline) -> BaselineReply:
    return BaselineReply(
        id=x.id,
        scope_id=x.scope_id,
        code=x.code,
        method=x.method,
        source=x.source,
        split=x.split,
        eval_set=x.eval_set,
        checkpoint_rule=x.checkpoint_rule,
        step=x.step,
        metrics=dict(x.metrics),
        citation=x.citation,
        run_id=x.run_id,
        test_eval_id=x.test_eval_id,
        registered_by=dict(x.registered_by),
        version=x.version,
        updated_at=x.updated_at,
    )


def _t(x: TestEval) -> TestEvalReply:
    return TestEvalReply(
        id=x.id,
        variant_id=x.variant_id,
        run_id=x.run_id,
        checkpoint=dict(x.checkpoint),
        state=x.state,
        split_hash=x.split_hash,
        metrics=dict(x.metrics),
        requested_by=dict(x.requested_by),
        decided_at=x.decided_at,
        executed_at=x.executed_at,
        superseded_by=x.superseded_by,
        supersede_reason=x.supersede_reason,
        version=x.version,
        created_at=x.created_at,
    )


Scope = Annotated[str | None, Query(max_length=1024)]


@router.get("/findings", responses=_ERRORS)
async def list_findings(
    principal: SdkReader, service: Service, scope: Scope = None
) -> list[FindingReply]:
    check_scope_owner(principal, scope)
    return [_f(x) for x in await service.store.findings(principal.tenant(), scope)]


@router.post("/findings", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_finding(body: FindingBody, principal: SdkWriter, service: Service) -> FindingReply:
    check_scope_owner(principal, body.scope)
    try:
        return _f(
            await service.add_finding(
                principal.tenant(),
                body.scope,
                body.kind,
                body.title,
                body.body,
                evidence=[(e.kind, e.id) for e in body.evidence],
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.get("/findings/{finding_id}", responses=_ERRORS)
async def get_finding(finding_id: UUID, principal: SdkReader, service: Service) -> FindingReply:
    try:
        return _f(await service.store.get_finding(principal.tenant(), finding_id))
    except _HANDLED as error:
        _fail(error)


@router.patch("/findings/{finding_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_finding(
    finding_id: UUID, body: FindingPatch, principal: SdkWriter, service: Service
) -> FindingReply:
    ctx = principal.tenant()
    try:
        found = await service.store.get_finding(ctx, finding_id)
        changes = body.model_dump(exclude_unset=True, exclude={"version"})
        return _f(await service.update_finding(ctx, replace(found, **changes), body.version))
    except _HANDLED as error:
        _fail(error)


@router.delete("/findings/{finding_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_finding(
    finding_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> Response:
    """With every link to it. Only you can do this, not a bot."""
    try:
        await service.store.delete_finding(principal.tenant(), finding_id, version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post(
    "/findings/{finding_id}/idea", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def idea_from_finding(
    finding_id: UUID, body: IdeaFromFinding, principal: SdkWriter, service: Service
) -> dict[str, Any]:
    try:
        idea = await service.idea_from_finding(
            principal.tenant(), finding_id, body.slug, body.title
        )
    except _HANDLED as error:
        _fail(error)
    return {"id": str(idea.id), "slug": idea.slug, "title": idea.title}


@router.get("/claims", responses=_ERRORS)
async def list_claims(
    principal: SdkReader, service: Service, scope: Scope = None
) -> list[ClaimReply]:
    check_scope_owner(principal, scope)
    return [_c(x) for x in await service.store.claims(principal.tenant(), scope)]


@router.post("/claims", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_claim(body: ClaimBody, principal: SdkWriter, service: Service) -> ClaimReply:
    check_scope_owner(principal, body.scope)
    try:
        return _c(
            await service.add_claim(
                principal.tenant(),
                body.scope,
                body.paper_kind,
                body.paper_id,
                body.statement,
                body.anchor,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.patch("/claims/{claim_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def check_claim(
    claim_id: UUID, body: ClaimPatch, principal: SdkWriter, service: Service
) -> ClaimReply:
    try:
        return _c(
            await service.check_claim(
                principal.tenant(), claim_id, body.status, body.note, body.version
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/claims/{claim_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_claim(
    claim_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> Response:
    try:
        await service.store.delete_claim(principal.tenant(), claim_id, version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/baselines", responses=_ERRORS)
async def list_baselines(
    principal: SdkReader, service: Service, scope: Scope = None
) -> list[BaselineReply]:
    check_scope_owner(principal, scope)
    return [_b(x) for x in await service.store.baselines(principal.tenant(), scope)]


@router.post("/baselines", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_baseline(body: BaselineBody, principal: SdkWriter, service: Service) -> BaselineReply:
    check_scope_owner(principal, body.scope)
    try:
        return _b(
            await service.register_baseline(
                principal.tenant(),
                body.scope,
                body.method,
                body.source,
                split=body.split,
                eval_set=body.eval_set,
                checkpoint_rule=body.checkpoint_rule,
                step=body.step,
                metrics=dict(body.metrics),
                citation=body.citation,
                run_id=body.run_id,
                test_eval_id=body.test_eval_id,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.patch("/baselines/{baseline_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_baseline(
    baseline_id: UUID, body: BaselinePatch, principal: SdkWriter, service: Service
) -> BaselineReply:
    ctx = principal.tenant()
    try:
        found = await service.store.get_baseline(ctx, baseline_id)
        changes = body.model_dump(exclude_unset=True, exclude={"version"})
        if "metrics" in changes and found.source != "reported":
            raise InvalidFinding("metrics")
        saved = await service.store.save_baseline(
            ctx, replace(found, **changes), service.now(), expected=body.version
        )
    except _HANDLED as error:
        _fail(error)
    return _b(saved)


@router.get("/test-evals", responses=_ERRORS)
async def list_test_evals(
    principal: SdkReader, service: Service, variant_id: UUID | None = None
) -> list[TestEvalReply]:
    return [_t(x) for x in await service.store.test_evals(principal.tenant(), variant_id)]


@router.post(
    "/variants/{variant_id}/test-evals", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def request_test_eval(
    variant_id: UUID, body: TestEvalBody, principal: SdkWriter, service: Service
) -> TestEvalReply:
    try:
        return _t(
            await service.request_test_eval(
                principal.tenant(),
                variant_id,
                body.run_id,
                body.checkpoint,
                supersede_reason=body.supersede_reason,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post("/test-evals/{eval_id}/decision", openapi_extra=_WRITE, responses=_ERRORS)
async def decide_test_eval(
    eval_id: UUID, body: DecisionBody, principal: RecentPrincipal, service: Service
) -> TestEvalReply:
    try:
        return _t(
            await service.decide_test_eval(principal.tenant(), eval_id, body.approve, body.version)
        )
    except _HANDLED as error:
        _fail(error)


@router.post("/test-evals/{eval_id}/result", openapi_extra=_WRITE, responses=_ERRORS)
async def test_eval_result(
    eval_id: UUID, body: ResultBody, principal: SdkWriter, service: Service
) -> TestEvalReply:
    try:
        return _t(
            await service.test_eval_result(
                principal.tenant(),
                eval_id,
                dict(body.metrics),
                body.split_hash,
                {"kind": "user", "via": "sdk"},
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.get("/test-evals/{eval_id}", responses=_ERRORS)
async def get_test_eval(eval_id: UUID, principal: SdkReader, service: Service) -> TestEvalReply:
    try:
        return _t(await service.store.get_test_eval(principal.tenant(), eval_id))
    except _HANDLED as error:
        _fail(error)


class ReferenceReply(_Body):
    value: float | None


@router.get("/variants/{variant_id}/reference", responses=_ERRORS)
async def reference(
    variant_id: UUID,
    principal: SdkReader,
    service: Service,
    metric: Annotated[str, Query(min_length=1, max_length=128)],
    step: Annotated[int, Query(ge=0)],
) -> ReferenceReply:
    try:
        return ReferenceReply(
            value=await service.parent_value(principal.tenant(), variant_id, metric, step)
        )
    except _HANDLED as error:
        _fail(error)
