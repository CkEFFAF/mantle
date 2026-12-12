"""Personal evaluation case management and aggregate results for the signed-in owner."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.evaluations import PostgresEvaluationStore
from mantle.substrate.evaluations_protocol import EvaluationCase, EvaluationRun, EvaluationSignals
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/evals", tags=["evaluations"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "A browser session is required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Memory or case unavailable"},
    409: {"model": ErrorEnvelope, "description": "No personal cases available"},
    422: {"model": ErrorEnvelope, "description": "Invalid evaluation parameters"},
    503: {"model": ErrorEnvelope, "description": "Evaluation storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_CREATE = {"x-mantle-idempotent": True}


class AddCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: UUID
    query: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]+$"
        ),
    ]


class StartEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite: Literal["personal"]


@dataclass(frozen=True, slots=True)
class EvaluationStatus(EvaluationRun):
    delayed: bool


class EvaluationCreated(BaseModel):
    id: UUID


class CaseList(BaseModel):
    owner_id: UUID
    items: list[EvaluationCase]
    before: UUID | None


async def evaluation_store(request: Request) -> PostgresEvaluationStore:
    return PostgresEvaluationStore(await identity_database(request))


Store = Annotated[PostgresEvaluationStore, Depends(evaluation_store)]


def _missing() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Evaluation case or memory unavailable", status_code=404)


@router.get("/signals", responses=_ERRORS, openapi_extra=_READ)
async def signals(
    request: Request, response: Response, principal: BrowserPrincipal, store: Store
) -> EvaluationSignals:
    response.headers["Cache-Control"] = "no-store"
    clock: Clock = request.app.state.memory_clock
    return await store.signals(principal.tenant(), clock.now())


@router.get("/cases", responses=_ERRORS, openapi_extra=_READ)
async def cases(
    response: Response,
    principal: BrowserPrincipal,
    store: Store,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> CaseList:
    response.headers["Cache-Control"] = "no-store"
    rows = await store.cases(principal.tenant(), before=before, limit=limit + 1)
    return CaseList(
        owner_id=principal.user_id,
        items=rows[:limit],
        before=rows[limit - 1].id if len(rows) > limit else None,
    )


@router.post(
    "/cases",
    status_code=201,
    response_model=EvaluationCreated,
    responses=_ERRORS,
    openapi_extra=_CREATE,
)
async def add_case(
    body: AddCase,
    request: Request,
    principal: BrowserPrincipal,
    store: Store,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()
    clock: Clock = request.app.state.memory_clock
    ids: IdSource = request.app.state.memory_ids

    async def create(work: UnitOfWork | None) -> WriteResponse:
        case_id = ids()
        if not await store.add(ctx, case_id, body.memory_id, body.query, clock.now(), work=work):
            _missing()
        return WriteResponse(201, {"id": str(case_id)})

    return await idem.execute(ctx, body.model_dump(mode="json"), create)


@router.delete("/cases/{case_id}", status_code=204, responses=_ERRORS, openapi_extra=_READ)
async def remove_case(case_id: UUID, principal: BrowserPrincipal, store: Store) -> Response:
    if not await store.remove(principal.tenant(), case_id):
        _missing()
    return Response(status_code=204)


@router.get("/runs", responses=_ERRORS, openapi_extra=_READ)
async def runs(
    request: Request, response: Response, principal: BrowserPrincipal, store: Store
) -> list[EvaluationStatus]:
    response.headers["Cache-Control"] = "no-store"
    clock: Clock = request.app.state.memory_clock
    cutoff = clock.now() - timedelta(minutes=5)
    # A stopped worker and exhausted retries both leave unfinished rows. Never infer
    # success or failure from elapsed time, but let the owner start a fresh run.
    return [
        EvaluationStatus(
            run.id,
            run.trigger,
            run.metrics,
            run.started_at,
            run.ended_at,
            delayed=run.ended_at is None and run.started_at <= cutoff,
        )
        for run in await store.runs(principal.tenant())
    ]


@router.post(
    "/runs",
    status_code=202,
    response_model=EvaluationCreated,
    responses=_ERRORS,
    openapi_extra=_CREATE,
)
async def start_run(
    body: StartEvaluation,
    request: Request,
    principal: BrowserPrincipal,
    store: Store,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()
    clock: Clock = request.app.state.memory_clock
    ids: IdSource = request.app.state.memory_ids

    async def start(work: UnitOfWork | None) -> WriteResponse:
        run_id = ids()
        if not await store.start(ctx, run_id, clock.now(), work=work):
            raise MantleError(
                ErrorCode.STATE_CONFLICT, "No personal evaluation cases", status_code=409
            )
        return WriteResponse(202, {"id": str(run_id)})

    return await idem.execute(ctx, body.model_dump(mode="json"), start)


def install(app: FastAPI) -> None:
    app.include_router(router)
