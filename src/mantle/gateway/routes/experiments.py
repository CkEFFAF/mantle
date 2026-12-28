"""Experiments and metrics, written by the Python SDK and read by the dashboard (focus F-03).

Scripts authenticate with a personal access token that has ``experiments.write``; the web
client uses the browser session. A running experiment that has not been heard from for
``STALE_AFTER`` is marked ``crashed`` when the owner next lists experiments.
"""

from datetime import datetime, timedelta
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import (
    MAX_POINTS_PER_BATCH,
    Experiment,
    ExperimentChanges,
    ExperimentDraft,
    ExperimentNotFound,
    ExperimentStatus,
    InvalidMetrics,
    MetricPoint,
)
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunNotFound

from ..authentication import identity_database, require_grant

router = APIRouter(tags=["experiments"])
STALE_AFTER = timedelta(minutes=10)
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Experiment unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid experiment or metrics"},
    503: {"model": ErrorEnvelope, "description": "Experiment storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
Reader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
Writer = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]
Project = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,127}$")]
Notes = Annotated[str, StringConstraints(max_length=10000)]
Host = Annotated[str, StringConstraints(max_length=255)]


class ExperimentReply(BaseModel):
    id: UUID
    project: str
    name: str
    status: ExperimentStatus
    config: dict[str, JsonValue]
    summary: dict[str, JsonValue]
    tags: list[str]
    notes: str
    host: str | None
    device_id: UUID | None
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime
    finished_at: datetime | None


class ExperimentList(BaseModel):
    items: list[ExperimentReply]
    next_cursor: str | None


class ProjectReply(BaseModel):
    project: str
    experiments: int
    running: int
    last_at: datetime


class CreateExperiment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: Project
    name: Name
    config: dict[str, JsonValue] = Field(default_factory=dict)
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    notes: Notes = ""
    host: Host | None = None
    device_id: UUID | None = None


class UpdateExperiment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    status: ExperimentStatus | None = None
    summary: dict[str, JsonValue] | None = None
    config: dict[str, JsonValue] | None = None
    tags: list[Tag] | None = Field(default=None, max_length=20)
    notes: Notes | None = None


class PointBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Key
    step: int = Field(ge=0, le=2**62)
    value: float = Field(allow_inf_nan=False)
    at: datetime | None = None


class LogBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    points: list[PointBody] = Field(max_length=MAX_POINTS_PER_BATCH)


class LogReply(BaseModel):
    accepted: int


class MetricKeyReply(BaseModel):
    key: str
    points: int
    last_step: int
    last_value: float


class SeriesReply(BaseModel):
    key: str
    steps: list[int]
    values: list[float]


def _experiment(found: Experiment) -> ExperimentReply:
    return ExperimentReply(
        id=found.id,
        project=found.project,
        name=found.name,
        status=found.status,
        config=found.config,
        summary=found.summary,
        tags=list(found.tags),
        notes=found.notes,
        host=found.host,
        device_id=found.device_id,
        created_at=found.created_at,
        updated_at=found.updated_at,
        last_seen_at=found.last_seen_at,
        finished_at=found.finished_at,
    )


def _missing() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Experiment unavailable", status_code=404) from None


def _invalid(error: InvalidMetrics) -> NoReturn:
    raise MantleError(ErrorCode.VALIDATION_FAILED, str(error), status_code=422) from None


def _cursor(raw: str | None) -> tuple[datetime, UUID] | None:
    if raw is None:
        return None
    stamp, _, ident = raw.partition("_")
    try:
        return datetime.fromisoformat(stamp), UUID(ident)
    except ValueError:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid cursor", status_code=422) from None


class Stores:
    def __init__(
        self,
        store: PostgresExperimentStore,
        clock: Clock,
        ids: IdSource,
        runs: PostgresRunInfoStore | None = None,
    ) -> None:
        self.store = store
        self.runs = runs
        self.clock = clock
        self.ids = ids


async def stores(request: Request) -> Stores:
    database = await identity_database(request)
    return Stores(
        PostgresExperimentStore(database),
        request.app.state.experiment_clock,
        request.app.state.experiment_ids,
        PostgresRunInfoStore(
            database, PostgresEventLog(database, request.app.state.experiment_clock)
        ),
    )


Found = Annotated[Stores, Depends(stores)]


@router.get("/v1/experiments", openapi_extra=_READ, responses=_ERRORS)
async def list_experiments(
    request: Request,
    response: Response,
    principal: Reader,
    found: Found,
    project: Project | None = None,
    status: ExperimentStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=100)] = None,
) -> ExperimentList:
    response.headers["Cache-Control"] = "no-store"
    tenant, now = principal.tenant(), found.clock.now()
    await found.store.mark_stale(tenant, now - STALE_AFTER, now)
    from .research_sync import reconcile_runs

    await reconcile_runs(request, tenant)
    page = await found.store.page(
        tenant, project=project, status=status, limit=limit, cursor=_cursor(cursor)
    )
    after = page.next_cursor
    return ExperimentList(
        items=[_experiment(e) for e in page.items],
        next_cursor=None if after is None else f"{after[0].isoformat()}_{after[1]}",
    )


@router.get("/v1/experiment-projects", openapi_extra=_READ, responses=_ERRORS)
async def list_projects(principal: Reader, found: Found) -> list[ProjectReply]:
    return [
        ProjectReply(
            project=p.project, experiments=p.experiments, running=p.running, last_at=p.last_at
        )
        for p in await found.store.projects(principal.tenant())
    ]


@router.post("/v1/experiments", status_code=201, openapi_extra=_READ, responses=_ERRORS)
async def create_experiment(
    body: CreateExperiment, principal: Writer, found: Found
) -> ExperimentReply:
    draft = ExperimentDraft(
        found.ids(),
        body.project,
        body.name,
        body.config,
        tuple(body.tags),
        body.notes,
        body.host,
        body.device_id,
    )
    try:
        made = await found.store.create(principal.tenant(), draft, found.clock.now())
    except InvalidMetrics as error:
        _invalid(error)
    except ExperimentNotFound:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "The device is not available", status_code=422
        ) from None
    return _experiment(made)


@router.get("/v1/experiments/{experiment_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_experiment(experiment_id: UUID, principal: Reader, found: Found) -> ExperimentReply:
    got = await found.store.get(principal.tenant(), experiment_id)
    if got is None:
        _missing()
    return _experiment(got)


@router.patch("/v1/experiments/{experiment_id}", openapi_extra=_READ, responses=_ERRORS)
async def update_experiment(
    request: Request, experiment_id: UUID, body: UpdateExperiment, principal: Writer, found: Found
) -> ExperimentReply:
    changes = ExperimentChanges(
        name=body.name,
        status=body.status,
        summary=body.summary,
        tags=None if body.tags is None else tuple(body.tags),
        notes=body.notes,
        config=body.config,
    )
    try:
        changed = await found.store.update(
            principal.tenant(), experiment_id, changes, found.clock.now()
        )
    except InvalidMetrics as error:
        _invalid(error)
    except ExperimentNotFound:
        _missing()
    if body.status is not None and body.status != "running":
        from .research_sync import close_run

        await close_run(request, principal.tenant(), experiment_id, body.status)
    return _experiment(changed)


@router.delete(
    "/v1/experiments/{experiment_id}", status_code=204, openapi_extra=_READ, responses=_ERRORS
)
async def delete_experiment(experiment_id: UUID, principal: Writer, found: Found) -> Response:
    if found.runs is not None:
        try:
            info = await found.runs.get(principal.tenant(), experiment_id)
        except RunNotFound:
            info = None
        if info is not None and info.variant_id is not None:
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "A run linked to a variant can only be marked invalid",
                status_code=409,
                details={"reason": "linked_run"},
            )
    try:
        await found.store.delete(principal.tenant(), experiment_id)
    except ExperimentNotFound:
        _missing()
    return Response(status_code=204)


@router.post("/v1/experiments/{experiment_id}/metrics", openapi_extra=_READ, responses=_ERRORS)
async def log_metrics(
    experiment_id: UUID, body: LogBody, principal: Writer, found: Found
) -> LogReply:
    """Add metric points; an empty batch is a heartbeat."""
    now = found.clock.now()
    points = [MetricPoint(p.key, p.step, p.value, p.at or now) for p in body.points]
    try:
        accepted = await found.store.log(principal.tenant(), experiment_id, points, now)
    except ExperimentNotFound:
        _missing()
    except InvalidMetrics as error:
        _invalid(error)
    return LogReply(accepted=accepted)


@router.get("/v1/experiments/{experiment_id}/metrics", openapi_extra=_READ, responses=_ERRORS)
async def metric_keys(experiment_id: UUID, principal: Reader, found: Found) -> list[MetricKeyReply]:
    try:
        keys = await found.store.keys(principal.tenant(), experiment_id)
    except ExperimentNotFound:
        _missing()
    return [
        MetricKeyReply(key=k.key, points=k.points, last_step=k.last_step, last_value=k.last_value)
        for k in keys
    ]


@router.get("/v1/experiments/{experiment_id}/series", openapi_extra=_READ, responses=_ERRORS)
async def metric_series(
    experiment_id: UUID,
    principal: Reader,
    found: Found,
    key: Annotated[list[Key], Query(min_length=1, max_length=20)],
    max_points: Annotated[int, Query(ge=2, le=5000)] = 1000,
) -> list[SeriesReply]:
    try:
        series = await found.store.series(principal.tenant(), experiment_id, key, max_points)
    except ExperimentNotFound:
        _missing()
    return [
        SeriesReply(key=name, steps=[p.step for p in points], values=[p.value for p in points])
        for name, points in series.items()
    ]


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.experiment_clock = clock
    app.state.experiment_ids = ids
    app.include_router(router)
