"""Tasks and runs (M2-14, m22)."""

from contextlib import suppress
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.auth.principal import background_principal, with_memberships
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.runtime.placement import DeviceJob
from mantle.runtime.progress import report_of
from mantle.runtime.tasks import TaskService
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.groups_protocol import Membership
from mantle.substrate.handoff_documents import PostgresHandoffDocumentStore
from mantle.substrate.protocol import Owner, UnitOfWork
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_protocol import SLUG
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import (
    InvalidTask,
    Run,
    RunNotFound,
    RunStatus,
    Task,
    TaskChanges,
    TaskConflict,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    TaskStatus,
    WaitingOn,
)
from mantle.substrate.teams_protocol import root_of, team_members

from ..authentication import (
    BrowserPrincipal,
    CurrentPrincipal,
    authorize_scope,
    identity_database,
    require_step_up,
)
from ..idempotency import IdempotentRequest, WriteResponse
from ..supervision import supervisor

router = APIRouter(tags=["tasks"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Task or run unavailable"},
    409: {"model": ErrorEnvelope, "description": "The task changed or cannot make that move"},
    422: {"model": ErrorEnvelope, "description": "Invalid task"},
    503: {"model": ErrorEnvelope, "description": "Task storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_PAT_READ = {**_READ, "x-mantle-grant": GrantOperation.TASKS_READ.value}
TaskReader = CurrentPrincipal
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(max_length=20000)]
ScopeId = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class StepReply(BaseModel):
    title: str
    state: Literal["todo", "doing", "done"]


class ProgressReply(BaseModel):
    """How far a task is, as its bot last reported it (0021)."""

    percent: int | None
    now: str | None
    next: str | None
    steps: list[StepReply]
    due: datetime | None
    at: datetime | None


def progress_reply(task: Task) -> ProgressReply | None:
    found = report_of(task.progress)
    return None if found is None else ProgressReply.model_validate(asdict(found))


class TaskReply(BaseModel):
    id: UUID
    bot_id: UUID
    scope_id: str | None
    conversation_id: UUID | None
    title: str
    description: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    waiting_reason: str | None
    progress: dict[str, JsonValue]
    report: ProgressReply | None = None
    priority: int
    parent_id: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime
    has_device_job: bool = False
    trigger_id: UUID | None = None
    workflow_run_id: UUID | None = None
    team: UUID | None = None
    """The first task of the team it belongs to (0022)."""


class RunReply(BaseModel):
    id: UUID
    task_id: UUID
    bot_id: UUID
    attempt: int
    status: RunStatus
    summary: str | None
    error_code: str | None
    started_at: datetime
    ended_at: datetime | None
    tainted_by: tuple[str, ...] = ()
    device_id: UUID | None = None
    lease_epoch: int = 0


class CreateTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_id: UUID
    title: Title
    description: Description = ""
    scope_id: ScopeId | None = None
    priority: int = Field(default=0, ge=-100, le=100)
    parent_id: UUID | None = None
    device_job: DeviceJob | None = Field(default=None, repr=False)
    shared_project_id: ScopeId | None = None


class UpdateTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    title: Title | None = None
    description: Description | None = None
    priority: int | None = Field(default=None, ge=-100, le=100)


def _task(task: Task) -> TaskReply:
    return TaskReply(
        id=task.id,
        bot_id=task.bot_id,
        scope_id=task.scope_id,
        conversation_id=task.conversation_id,
        title=task.title,
        description=task.description,
        status=task.status,
        waiting_on=task.waiting_on,
        waiting_reason=task.waiting_reason,
        progress=task.progress,
        report=progress_reply(task),
        priority=task.priority,
        parent_id=task.parent_id,
        version=task.version,
        created_at=task.created_at,
        updated_at=task.updated_at,
        has_device_job=task.has_device_job,
        trigger_id=task.trigger_id,
        workflow_run_id=task.workflow_run_id,
        team=root_of(task) if team_members(task) else None,
    )


def _run(run: Run) -> RunReply:
    return RunReply(
        id=run.id,
        task_id=run.task_id,
        bot_id=run.bot_id,
        attempt=run.attempt,
        status=run.status,
        summary=run.summary,
        error_code=run.error_code,
        started_at=run.started_at,
        ended_at=run.ended_at,
        tainted_by=run.tainted_by,
        device_id=run.device_id,
        lease_epoch=run.lease_epoch,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, TaskConflict):
        if error.reason == "transition":
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "The task cannot make that move from its current state",
                status_code=409,
                details={"reason": "invalid_transition"},
            ) from None
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The task changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Task or run unavailable", status_code=404) from None


class Services:
    def __init__(self, store: PostgresTaskStore, service: TaskService, clock: Clock) -> None:
        self.store = store
        self.service = service
        self.clock = clock


async def services(request: Request) -> Services:
    database = await identity_database(request)
    clock: Clock = request.app.state.task_clock
    store = PostgresTaskStore(
        database,
        PostgresEventLog(database, clock),
        close_episodes=request.app.state.local_background_models,
    )
    await supervisor(request)  # Started runs go to the process's supervisor.
    service: TaskService = request.app.state.supervised_service
    return Services(store, service, clock)


Found = Annotated[Services, Depends(services)]


async def _validate_shared_project(
    request: Request, principal: Principal, clock: Clock, project: str
) -> None:
    root, _, segment = project.partition("/")
    try:
        group = UUID(root.removeprefix("group:"))
        if (
            root != f"group:{group}"
            or not segment.startswith("project:")
            or not SLUG.fullmatch(segment.removeprefix("project:"))
        ):
            raise ValueError
    except ValueError:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid shared project scope", status_code=422
        ) from None
    db = await identity_database(request)
    events = PostgresEventLog(db, clock)
    memberships = await PostgresGroupStore(db, events).memberships(principal.user_id)
    if not any(membership.group_id == group for membership in memberships):
        _fail(TaskNotFound())
    # Only the project lookup needs this current group, and it only needs read access.
    reader = with_memberships(
        background_principal(principal.user_id), (Membership(group, "viewer"),)
    )
    scope = await PostgresScopeStore(db, events).get(reader.tenant(), project)
    if (
        scope is None
        or scope.owner != Owner.group(group)
        or scope.kind != "project"
        or scope.parent_id != root
        or scope.status != "active"
    ):
        _fail(TaskNotFound())


@router.get("/v1/tasks", openapi_extra=_PAT_READ, responses=_ERRORS)
async def list_tasks(
    request: Request,
    response: Response,
    principal: TaskReader,
    found: Found,
    bot: UUID | None = None,
    status: TaskStatus | None = None,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
    conversation: UUID | None = None,
    active_only: bool = False,
    cursor: Annotated[
        str | None, Query(max_length=100, description="Last task's created_at and id joined by _")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[TaskReply]:
    response.headers["Cache-Control"] = "no-store"
    root = f"user:{principal.user_id}"
    if principal.kind is PrincipalKind.PAT:
        await authorize_scope(
            request,
            principal,
            GrantOperation.TASKS_READ,
            scope if scope is not None else root,
            include_descendants=scope is None,
        )
    after = None
    if cursor is not None:
        stamp, _, ident = cursor.partition("_")
        try:
            created = datetime.fromisoformat(stamp)
            if created.tzinfo is None:
                raise ValueError
            after = (created, UUID(ident))
        except ValueError:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Invalid task cursor", status_code=422
            ) from None
    filters = TaskFilter(
        bot_id=bot,
        status=status,
        scope_id=scope,
        conversation_id=conversation,
        active_only=active_only,
        cursor=after,
    )
    return [
        _task(t)
        for t in await found.store.list_tasks(principal.tenant(), filters, limit=limit)
        if principal.kind is not PrincipalKind.PAT
        or scope is not None
        or t.scope_id is None
        or t.scope_id == root
        or t.scope_id.startswith(root + "/")
    ]


@router.post(
    "/v1/tasks",
    status_code=201,
    response_model=TaskReply,
    openapi_extra={"x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def create_task(
    body: CreateTask,
    request: Request,
    principal: BrowserPrincipal,
    found: Found,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    ids: IdSource = request.app.state.task_ids
    shared_project = body.shared_project_id
    if shared_project is not None:
        if body.scope_id is not None or body.parent_id is not None or body.device_job is not None:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "A shared project can only be bound to a standalone task",
                status_code=422,
            )
        await _validate_shared_project(request, principal, found.clock, shared_project)
    if body.device_job is not None:
        if not request.app.state.action_permissions:
            raise MantleError(ErrorCode.NOT_FOUND, "Device jobs are disabled", status_code=404)
        await require_step_up(request, principal)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        db = await identity_database(request)
        events = PostgresEventLog(db, found.clock)
        spec = body.device_job
        if spec is not None:
            bot = await PostgresBotStore(db, events).get(tenant, body.bot_id, work=work)
            if bot is None or (spec.deadline and spec.deadline <= found.clock.now()):
                raise MantleError(
                    ErrorCode.VALIDATION_FAILED, "Bot or deadline unavailable", status_code=422
                )
            targets = set(spec.targets(bot))
            if (
                not targets
                or spec.device_id
                and spec.eligible_ids(bot)
                and spec.device_id not in spec.eligible_ids(bot)
                or not set(spec.data_devices).issubset(targets)
            ):
                raise MantleError(
                    ErrorCode.VALIDATION_FAILED, "No valid device placement", status_code=422
                )
            devices = await PostgresDeviceRegistry(db, events).placement_options(
                tenant, tuple(spec.data_devices or targets), found.clock.now(), work=work
            )
            if not devices:
                raise MantleError(
                    ErrorCode.VALIDATION_FAILED, "Device unavailable", status_code=422
                )
        author: JsonObject = {"kind": "user", "id": str(tenant.user_id)}
        if shared_project is not None:
            author["shared_project_id"] = shared_project
        draft = TaskDraft(
            ids(),
            body.bot_id,
            body.title,
            author,
            body.description,
            body.scope_id,
            None,
            body.priority,
            body.parent_id,
            device_job=None if spec is None else spec.model_dump(mode="json"),
        )
        try:
            async with db.unit_of_work(tenant, work) as unit:
                if shared_project is not None:
                    bot = await PostgresBotStore(db, events).get(tenant, body.bot_id, work=unit)
                    if (
                        bot is None
                        or bot.status != "active"
                        or bot.runtime.get("kind") != "native"
                        or shared_project not in bot.projects
                    ):
                        raise TaskNotFound
                task = await found.store.create(tenant, draft, found.clock.now(), work=unit)
        except InvalidTask:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Device plan unavailable", status_code=422
            ) from None
        except TaskNotFound as error:
            if shared_project is not None:
                _fail(error)
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "The bot, scope or parent task is not available",
                status_code=422,
            ) from None
        return WriteResponse(201, _task(task).model_dump(mode="json"))

    omitted = {
        field for field in ("device_job", "shared_project_id") if getattr(body, field) is None
    }
    response = await idem.execute(
        tenant,
        body.model_dump(mode="json", exclude=omitted),
        create,
    )
    if response.status_code == 201:
        if getattr(request.app.state, "run_bots", True):
            request.app.state.supervision_run_wake.set()
        else:
            await found.service.fill(tenant, body.bot_id)
    return response


@router.get("/v1/tasks/{task_id}", openapi_extra=_PAT_READ, responses=_ERRORS)
async def get_task(
    request: Request, task_id: UUID, principal: TaskReader, found: Found
) -> TaskReply:
    return _task(await _read_task(request, task_id, principal, found))


class HandoffDocumentReply(BaseModel):
    id: UUID
    name: str
    text: str
    trust: Literal["internal", "untrusted"]
    created_at: datetime


@router.get(
    "/v1/tasks/{task_id}/documents", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS
)
async def task_documents(
    request: Request, task_id: UUID, principal: BrowserPrincipal, found: Found
) -> list[HandoffDocumentReply]:
    """The long texts one bot gave another with this task (0015 §4.1)."""
    await _read_task(request, task_id, principal, found)
    store = PostgresHandoffDocumentStore(await identity_database(request))
    return [
        HandoffDocumentReply(
            id=d.id,
            name=d.name,
            text=d.body,
            trust="untrusted" if d.trust == "untrusted" else "internal",
            created_at=d.created_at,
        )
        for d in await store.of_task(principal.tenant(), task_id)
    ]


async def _read_task(request: Request, task_id: UUID, principal: Principal, found: Found) -> Task:
    task = await found.store.get(principal.tenant(), task_id)
    if task is None:
        _fail(TaskNotFound())
    if principal.kind is PrincipalKind.PAT:
        await authorize_scope(
            request,
            principal,
            GrantOperation.TASKS_READ,
            task.scope_id or f"user:{principal.user_id}",
        )
    return task


@router.patch("/v1/tasks/{task_id}", openapi_extra=_READ, responses=_ERRORS)
async def update_task(
    task_id: UUID, body: UpdateTask, principal: BrowserPrincipal, found: Found
) -> TaskReply:
    changes = TaskChanges(title=body.title, description=body.description, priority=body.priority)
    try:
        task = await found.store.update(
            principal.tenant(), task_id, changes, body.version, found.clock.now()
        )
    except (TaskNotFound, TaskConflict) as error:
        _fail(error)
    return _task(task)


async def _move(
    found: Found, principal: Principal, task_id: UUID, action: Literal["pause", "resume", "cancel"]
) -> TaskReply:
    service = found.service
    operation = {"pause": service.pause, "resume": service.resume, "cancel": service.cancel}
    try:
        task = await operation[action](principal.tenant(), task_id)
    except (TaskNotFound, TaskConflict) as error:
        _fail(error)
    return _task(task)


@router.post("/v1/tasks/{task_id}/pause", openapi_extra=_READ, responses=_ERRORS)
async def pause_task(task_id: UUID, principal: BrowserPrincipal, found: Found) -> TaskReply:
    return await _move(found, principal, task_id, "pause")


@router.post("/v1/tasks/{task_id}/resume", openapi_extra=_READ, responses=_ERRORS)
async def resume_task(task_id: UUID, principal: BrowserPrincipal, found: Found) -> TaskReply:
    return await _move(found, principal, task_id, "resume")


@router.post("/v1/tasks/{task_id}/cancel", openapi_extra=_READ, responses=_ERRORS)
async def cancel_task(task_id: UUID, principal: BrowserPrincipal, found: Found) -> TaskReply:
    return await _move(found, principal, task_id, "cancel")


@router.post(
    "/v1/tasks/{task_id}/team/stop", status_code=204, openapi_extra=_READ, responses=_ERRORS
)
async def stop_team(task_id: UUID, principal: BrowserPrincipal, found: Found) -> Response:
    """Stop everyone who works on the request that this task started. Nobody is woken to merge."""
    tenant = principal.tenant()
    task = await found.store.get(tenant, task_id)
    if task is None or task.conversation_id is None or not team_members(task):
        _fail(TaskNotFound())
    root_id = root_of(task)
    try:
        await found.store.stop_team(tenant, root_id, found.clock.now())
    except TaskNotFound as error:
        _fail(error)
    # Marked first: whatever ends from here on wakes nobody. A part handed out in the meantime
    # is found by the second look.
    for _ in range(3):
        rows = await found.store.list_tasks(
            tenant, TaskFilter(conversation_id=task.conversation_id, active_only=True), limit=200
        )
        active = [row for row in rows if team_members(row) and root_of(row) == root_id]
        if not active:
            break
        for row in active:
            with suppress(TaskConflict, TaskNotFound):
                await found.service.cancel(tenant, row.id)
    return Response(status_code=204)


@router.get("/v1/tasks/{task_id}/runs", openapi_extra=_PAT_READ, responses=_ERRORS)
async def task_runs(
    request: Request, task_id: UUID, principal: TaskReader, found: Found
) -> list[RunReply]:
    tenant = principal.tenant()
    await _read_task(request, task_id, principal, found)
    return [_run(run) for run in await found.store.runs(tenant, task_id)]


@router.get("/v1/runs/{run_id}", openapi_extra=_PAT_READ, responses=_ERRORS)
async def get_run(request: Request, run_id: UUID, principal: TaskReader, found: Found) -> RunReply:
    run = await found.store.get_run(principal.tenant(), run_id)
    if run is None:
        _fail(RunNotFound())
    await _read_task(request, run.task_id, principal, found)
    return _run(run)


@router.post("/v1/runs/{run_id}/interrupt", status_code=202, openapi_extra=_READ, responses=_ERRORS)
async def interrupt_run(run_id: UUID, principal: BrowserPrincipal, found: Found) -> Response:
    """Ask the run to stop at its next safe point and wait for the user."""
    try:
        await found.service.interrupt(principal.tenant(), run_id)
    except RunNotFound as error:
        _fail(error)
    return Response(status_code=202)


def install(app: FastAPI, *, clock: Clock, ids: IdSource, user_limit: int = 10) -> None:
    app.state.task_clock = clock
    app.state.task_ids = ids
    app.state.task_user_limit = user_limit
    app.include_router(router)
