"""Run extensions over HTTP (m32 §3.2; R-02).

SDK calls (register, checkpoint, end) need ``experiments.write``; marking an outcome is a browser
action. Stopping a running run arrives with the queue and device jobs (R-05).
"""

from datetime import datetime
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.research.runs import Runs
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import ResearchConflict, ResearchNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import (
    EndReason,
    InvalidRun,
    Outcome,
    RunInfo,
    RunNotFound,
)

from ..authentication import CurrentPrincipal, identity_database, require_grant
from .research import authorize_research_project

router = APIRouter(prefix="/v1/research/runs", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunReply(_Body):
    experiment_id: UUID
    variant_id: UUID | None
    queue_item_id: UUID | None
    launched_by: dict[str, Any]
    snapshot: dict[str, Any]
    end_reason: EndReason | None
    end_note: str
    outcome: Outcome | None
    outcome_note: str
    stop_rule_id: UUID | None
    updated_at: datetime | None


class Curve(_Body):
    key: str
    steps: list[int]
    values: list[float]


class RunCurves(_Body):
    run_id: UUID
    series: list[Curve]


class RegisterBody(_Body):
    variant_id: UUID | None = None
    queue_item_id: UUID | None = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
    launched_by: dict[str, Any] = Field(default_factory=dict)


class CheckpointBody(_Body):
    path: str = Field(min_length=1, max_length=500)
    step: int = Field(ge=0)
    kind: str = Field(max_length=20)
    sha256: str | None = Field(default=None, max_length=80)


class EndBody(_Body):
    reason: EndReason
    note: str = Field(default="", max_length=2000)
    stop_rule_id: UUID | None = None


class OutcomeBody(_Body):
    outcome: Outcome | None
    note: str = Field(default="", max_length=2000)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, InvalidRun):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    if isinstance(error, ResearchConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "The variant changed", status_code=409
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (RunNotFound, InvalidRun, ResearchNotFound, ResearchConflict)


async def runs(request: Request) -> Runs:
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    return Runs(
        PostgresRunInfoStore(database, log), PostgresResearchStore(database, log), clock.now
    )


Service = Annotated[Runs, Depends(runs)]


async def _link_queue_item(
    request: Request, principal: Principal, item_id: UUID, run_id: UUID
) -> None:
    from mantle.substrate.research_queue import PostgresQueueStore
    from mantle.substrate.research_queue_protocol import QueueChanged, QueueNotFound

    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    store = PostgresQueueStore(database, PostgresEventLog(database, clock))
    try:
        # The worker's /started confirms launch. A later script may supply
        # a link for an older worker that started without pre-creating the run.
        item = await store.get_item(principal.tenant(), item_id)
        if item.state != "running" or item.run_id is not None:
            return
        await store.transition(
            principal.tenant(),
            item_id,
            ("running",),
            "running",
            clock.now(),
            run_id=run_id,
            expected_version=item.version,
        )
    except (QueueNotFound, QueueChanged):
        return


def _reply(info: RunInfo) -> RunReply:
    return RunReply(
        experiment_id=info.experiment_id,
        variant_id=info.variant_id,
        queue_item_id=info.queue_item_id,
        launched_by=dict(info.launched_by),
        snapshot=dict(info.snapshot),
        end_reason=info.end_reason,
        end_note=info.end_note,
        outcome=info.outcome,
        outcome_note=info.outcome_note,
        stop_rule_id=info.stop_rule_id,
        updated_at=info.updated_at,
    )


@router.get("/curves", responses=_ERRORS)
async def run_curves(
    request: Request,
    principal: SdkReader,
    run_id: Annotated[list[UUID], Query(min_length=1, max_length=50)],
    max_points: Annotated[int, Query(ge=2, le=1000)] = 600,
) -> list[RunCurves]:
    """Every metric of several runs in one answer; runs without metrics are left out."""
    store = PostgresExperimentStore(await identity_database(request))
    found = await store.curves(principal.tenant(), run_id, 200, max_points)
    return [
        RunCurves(
            run_id=run,
            series=[
                Curve(key=key, steps=[p.step for p in points], values=[p.value for p in points])
                for key, points in curves.items()
            ],
        )
        for run, curves in found.items()
    ]


@router.get("/{experiment_id}", responses=_ERRORS)
async def get_run(
    request: Request, experiment_id: UUID, principal: CurrentPrincipal, service: Service
) -> RunReply:
    from .research_sync import reconcile_runs

    ctx = principal.tenant()
    try:
        info = await service.store.get(ctx, experiment_id)
        scope = None
        if info.variant_id is not None:
            variant = await service.archive.get_variant(ctx, info.variant_id)
            scope = (await service.archive.get_idea(ctx, variant.idea_id)).scope_id
        await authorize_research_project(request, principal, GrantOperation.EXPERIMENTS_READ, scope)
        await reconcile_runs(request, ctx)
        return _reply(await service.store.get(ctx, experiment_id))
    except _HANDLED as error:
        _fail(error)


@router.get("", responses=_ERRORS)
async def variant_runs(
    request: Request,
    variant_id: Annotated[list[UUID], Query(min_length=1, max_length=50)],
    principal: SdkReader,
    service: Service,
) -> list[RunReply]:
    """Runs of one variant, or the 50 newest of each of several."""
    from .research_sync import reconcile_runs

    ctx = principal.tenant()
    await reconcile_runs(request, ctx)
    if len(variant_id) == 1:
        return [_reply(r) for r in await service.store.for_variant(ctx, variant_id[0])]
    return [_reply(r) for r in await service.store.for_variants(ctx, variant_id, 50)]


@router.put("/{experiment_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def register_run(
    request: Request,
    experiment_id: UUID,
    body: RegisterBody,
    principal: SdkWriter,
    service: Service,
) -> RunReply:
    try:
        info = await service.register(
            principal.tenant(),
            experiment_id,
            variant_id=body.variant_id,
            snapshot=body.snapshot,
            launched_by=body.launched_by,
            queue_item_id=body.queue_item_id,
        )
    except _HANDLED as error:
        _fail(error)
    if body.queue_item_id is not None:
        await _link_queue_item(request, principal, body.queue_item_id, experiment_id)
    return _reply(info)


@router.post("/{experiment_id}/checkpoints", openapi_extra=_WRITE, responses=_ERRORS)
async def add_checkpoint(
    experiment_id: UUID, body: CheckpointBody, principal: SdkWriter, service: Service
) -> RunReply:
    try:
        info = await service.checkpoint(
            principal.tenant(), experiment_id, body.model_dump(exclude_none=True)
        )
    except _HANDLED as error:
        _fail(error)
    return _reply(info)


@router.post("/{experiment_id}/end", openapi_extra=_WRITE, responses=_ERRORS)
async def end_run(
    experiment_id: UUID, body: EndBody, principal: SdkWriter, service: Service
) -> RunReply:
    if body.reason == "stopped_by_bot":
        _fail(InvalidRun("reason"))
    try:
        info = await service.end(
            principal.tenant(),
            experiment_id,
            body.reason,
            body.note,
            stop_rule_id=body.stop_rule_id,
        )
    except _HANDLED as error:
        _fail(error)
    return _reply(info)


@router.post("/{experiment_id}/outcome", openapi_extra=_WRITE, responses=_ERRORS)
async def mark_outcome(
    experiment_id: UUID, body: OutcomeBody, principal: SdkWriter, service: Service
) -> RunReply:
    try:
        info = await service.mark(principal.tenant(), experiment_id, body.outcome, body.note)
    except _HANDLED as error:
        _fail(error)
    return _reply(info)
