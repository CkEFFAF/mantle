"""Owner-only workflow definitions, runs and fenced external signals."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from starlette.exceptions import HTTPException
from starlette.types import Message, Receive, Scope, Send

from mantle.automation.graph import (
    WorkflowChanges,
    WorkflowDefinition,
    WorkflowGraph,
    WorkflowSignal,
)
from mantle.automation.workflow_import import ConfirmImport, ImportPreview, ImportSource, convert
from mantle.automation.workflows import WorkflowEngine
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.sealed_json import Unavailable
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.workflows import PostgresWorkflowStore
from mantle.substrate.workflows_protocol import (
    RunStatus,
    StepStatus,
    WorkflowConflict,
    WorkflowMissing,
)

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

# Allow even six-byte JSON escapes for the full 128 KiB UTF-8 limit.
_WIRE_LIMIT = 6 * 131072 + 4096


class _WorkflowRoute(APIRoute):
    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.endpoint not in (preview_import, confirm_import):
            await super().handle(scope, receive, send)
            return
        remaining = _WIRE_LIMIT

        async def bounded() -> Message:
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(status_code=413)
            return message

        await super().handle(scope, bounded, send)


async def _convert(request: Request, body: ImportSource) -> ImportPreview:
    slots: asyncio.Semaphore = request.app.state.workflow_import_slots
    if slots.locked():
        raise MantleError(ErrorCode.RATE_LIMITED, "Import capacity reached", status_code=429)
    await slots.acquire()
    # Keep the slot occupied until the parser really exits, including on disconnect.
    work = asyncio.create_task(asyncio.to_thread(convert, body))
    work.add_done_callback(lambda _: slots.release())
    return await asyncio.shield(work)


router = APIRouter(
    route_class=_WorkflowRoute,
    tags=["workflows"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422, 503)},
)
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-step-up": True, "x-mantle-idempotent": False}
_IDEM = {**_WRITE, "x-mantle-idempotent": True}


class WorkflowRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    version: int


class WorkflowInfo(WorkflowRef):
    name: str
    enabled: bool
    source: str
    created_at: datetime
    updated_at: datetime


class WorkflowReply(WorkflowInfo):
    graph: WorkflowGraph


class StartWorkflow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=1, strict=True)
    inputs: dict[str, JsonValue] = Field(default_factory=dict)


class WorkflowStepReply(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    node_id: str
    attempt: int
    ordinal: int
    kind: str
    status: StepStatus
    started_at: datetime
    ended_at: datetime | None
    wake_at: datetime | None
    task_id: UUID | None
    approval_id: UUID | None
    output: dict[str, JsonValue]


class WorkflowRunInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workflow_id: UUID
    workflow_version: int
    status: RunStatus
    revision: int
    active_nodes: tuple[str, ...]
    started_at: datetime
    ended_at: datetime | None
    wake_at: datetime | None
    stop: dict[str, JsonValue]


class WorkflowRunReply(WorkflowRunInfo):
    steps: list[WorkflowStepReply]


async def _engine(request: Request, response: Response) -> WorkflowEngine:
    response.headers["Cache-Control"] = "no-store"
    db = await identity_database(request)
    state = request.app.state
    events = PostgresEventLog(db, state.task_clock)
    return WorkflowEngine(
        PostgresWorkflowStore(db, events),
        PostgresTaskStore(db, events),
        PostgresBotStore(db, events),
        state.task_clock,
        state.task_ids,
    )


Engine = Annotated[WorkflowEngine, Depends(_engine)]


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except WorkflowMissing:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Workflow or resource unavailable", status_code=404
        ) from None
    except WorkflowConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Workflow changed or signal is stale", status_code=409
        ) from None
    except Unavailable:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Workflow storage unavailable", status_code=503
        ) from None
    except (ValueError, OverflowError, RecursionError):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid workflow or input", status_code=422
        ) from None


@router.get("/v1/workflows", openapi_extra=_READ)
async def list_workflows(
    principal: BrowserPrincipal,
    engine: Engine,
    after: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[WorkflowInfo]:
    with _errors():
        items = await engine.store.definitions(principal.tenant(), after, limit)
        return [WorkflowInfo.model_validate(item) for item in items]


@router.post("/v1/workflows", response_model=WorkflowRef, status_code=201, openapi_extra=_IDEM)
async def create_workflow(
    body: WorkflowDefinition, principal: RecentPrincipal, engine: Engine, idem: IdempotentRequest
) -> Response:
    ctx = principal.tenant()

    async def write(work: UnitOfWork | None) -> WriteResponse:
        with _errors():
            item = await engine.create(ctx, body, work=work)
            return WriteResponse(201, WorkflowRef.model_validate(item).model_dump(mode="json"))

    return await idem.execute(ctx, body.model_dump(mode="json"), write)


_IMPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    413: {"model": ErrorEnvelope},
    429: {"model": ErrorEnvelope},
}


@router.post("/v1/workflows/import", openapi_extra=_WRITE, responses=_IMPORT_RESPONSES)
async def preview_import(
    request: Request, body: ImportSource, principal: RecentPrincipal, engine: Engine
) -> ImportPreview:
    result = await _convert(request, body)
    if result.definition:
        with _errors():
            await engine.validate_resources(principal.tenant(), result.definition.graph)
    return result


@router.post(
    "/v1/workflows/import/confirm",
    responses=_IMPORT_RESPONSES,
    response_model=WorkflowRef,
    status_code=201,
    openapi_extra=_IDEM,
)
async def confirm_import(
    request: Request,
    body: ConfirmImport,
    principal: RecentPrincipal,
    engine: Engine,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()
    preview = await _convert(request, body)
    if preview.definition is None or preview.digest != body.digest:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Recheck the import preview", status_code=422
        )
    definition = preview.definition

    async def write(work: UnitOfWork | None) -> WriteResponse:
        with _errors():
            item = await engine.create(ctx, definition, work=work, imported=True)
            return WriteResponse(201, WorkflowRef.model_validate(item).model_dump(mode="json"))

    return await idem.execute(ctx, {"digest": body.digest}, write)


@router.get("/v1/workflows/{workflow_id}", openapi_extra=_READ)
async def get_workflow(
    workflow_id: UUID, principal: BrowserPrincipal, engine: Engine
) -> WorkflowReply:
    with _errors():
        return WorkflowReply.model_validate(await engine.fetch(principal.tenant(), workflow_id))


@router.patch("/v1/workflows/{workflow_id}", openapi_extra=_WRITE)
async def change_workflow(
    workflow_id: UUID, body: WorkflowChanges, principal: RecentPrincipal, engine: Engine
) -> WorkflowReply:
    with _errors():
        return WorkflowReply.model_validate(
            await engine.change(principal.tenant(), workflow_id, body)
        )


@router.delete("/v1/workflows/{workflow_id}", status_code=204, openapi_extra=_WRITE)
async def delete_workflow(
    workflow_id: UUID,
    version: Annotated[int, Query(ge=1)],
    principal: RecentPrincipal,
    engine: Engine,
) -> Response:
    with _errors():
        await engine.change(
            principal.tenant(), workflow_id, WorkflowChanges(version=version), delete=True
        )
    return Response(status_code=204)


@router.post(
    "/v1/workflows/{workflow_id}/runs",
    status_code=201,
    response_model=WorkflowRunInfo,
    openapi_extra=_IDEM,
)
async def start_workflow(
    workflow_id: UUID,
    body: StartWorkflow,
    principal: RecentPrincipal,
    engine: Engine,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()

    async def write(work: UnitOfWork | None) -> WriteResponse:
        with _errors():
            run = await engine.start(ctx, workflow_id, body.inputs, version=body.version, work=work)
            return WriteResponse(201, WorkflowRunInfo.model_validate(run).model_dump(mode="json"))

    return await idem.execute(ctx, body.model_dump(mode="json"), write)


@router.get("/v1/workflow-runs/{run_id}", openapi_extra=_READ)
async def get_workflow_run(
    run_id: UUID, principal: BrowserPrincipal, engine: Engine
) -> WorkflowRunReply:
    with _errors():
        return WorkflowRunReply.model_validate(await engine.inspect(principal.tenant(), run_id))


@router.post("/v1/workflow-runs/{run_id}/cancel", openapi_extra=_WRITE)
async def cancel_workflow_run(
    run_id: UUID, principal: RecentPrincipal, engine: Engine
) -> WorkflowRunInfo:
    with _errors():
        return WorkflowRunInfo.model_validate(await engine.cancel(principal.tenant(), run_id))


@router.post(
    "/v1/workflow-runs/{run_id}/signal", response_model=WorkflowRunInfo, openapi_extra=_IDEM
)
async def signal_workflow(
    run_id: UUID,
    body: WorkflowSignal,
    principal: RecentPrincipal,
    engine: Engine,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()

    async def write(work: UnitOfWork | None) -> WriteResponse:
        with _errors():
            run = await engine.signal(ctx, run_id, body, work=work)
            return WriteResponse(200, WorkflowRunInfo.model_validate(run).model_dump(mode="json"))

    return await idem.execute(ctx, body.model_dump(mode="json"), write)
