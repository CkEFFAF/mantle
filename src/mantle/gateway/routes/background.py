"""What a bot left running on a device: seen by the owner, with its log and a stop (0011 §4.6)."""

from contextlib import suppress
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.research.runs import Runs
from mantle.runtime.background import GRACE_S, ending_of
from mantle.runtime.epochs import is_service
from mantle.substrate.background import PostgresBackgroundStore
from mantle.substrate.background_protocol import (
    BackgroundCommand,
    BackgroundStatus,
    StoppedBy,
    Way,
)
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import ResearchNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunNotFound
from mantle.substrate.tasks import PostgresTaskStore

from ..authentication import BrowserPrincipal, identity_database
from ..background_log import LogReader
from ..run_records import say_who_stopped
from .tasks import ProgressReply, progress_reply

router = APIRouter(prefix="/v1/background", tags=["background"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    404: {"model": ErrorEnvelope, "description": "Command unavailable"},
}
_STOP_ERRORS = {
    **_ERRORS,
    409: {"model": ErrorEnvelope, "description": "The command is over"},
    503: {"model": ErrorEnvelope, "description": "The device did not answer"},
}
_ASK_S = 20


class BackgroundReply(BaseModel):
    id: UUID
    device_id: UUID
    device: str
    bot_id: UUID
    task_id: UUID
    conversation_id: UUID | None
    label: str
    command: str
    cwd: str
    admin: bool
    status: BackgroundStatus
    exit_code: int | None
    stopped_by: StoppedBy | None
    """Set while it still runs: it was asked to stop and saves its state."""
    started_at: datetime
    due_at: datetime | None
    """When the bot expected it to be over."""
    ended_at: datetime | None
    waking: bool
    """It ended a moment ago and the bot has not been woken yet."""
    report: ProgressReply | None = None
    epoch: int | None = None
    """Read from its log about once a minute."""
    epochs: int | None = None
    variant_id: UUID | None = None
    """The experiment record it belongs to."""
    run_id: UUID | None = None
    gpus: list[int] = []
    """The GPUs of the device it works on; empty while unknown."""
    gpu_name: str | None = None
    analysing: bool = False
    """It was stopped to be analysed by its bot."""
    trend: Way | None = None
    """Where the main validation metric is going; ``None`` without a main metric or a curve."""
    trend_metric: str | None = None
    best_step: int | None = None
    best_value: float | None = None
    after_best: int | None = None
    points: int = 0
    """How many numbers its script logged with the SDK."""


class BackgroundLog(BaseModel):
    text: str
    live: bool
    """Read from the device just now, not kept from when the command ended."""
    status: BackgroundStatus


async def _replies(
    db: Database, clock: Clock, ctx: TenantContext, rows: list[BackgroundCommand]
) -> list[BackgroundReply]:
    if not rows:
        return []
    events = PostgresEventLog(db, clock)
    registry, tasks = PostgresDeviceRegistry(db, events), PostgresTaskStore(db, events)
    names: dict[UUID, str] = {}
    for key in {row.device_id for row in rows}:
        device = await registry.get(ctx, key)
        names[key] = device.name if device else ""
    reports: dict[UUID, ProgressReply | None] = {}
    waiting_for_user: set[UUID] = set()
    for key in {row.task_id for row in rows}:
        task = await tasks.get(ctx, key)
        reports[key] = progress_reply(task) if task else None
        if task and task.status == "waiting" and task.waiting_on == "user":
            waiting_for_user.add(key)
    return [
        BackgroundReply(
            id=row.id,
            device_id=row.device_id,
            device=names[row.device_id],
            bot_id=row.bot_id,
            task_id=row.task_id,
            conversation_id=row.conversation_id,
            label=row.label,
            command=row.command,
            cwd=row.cwd,
            admin=row.admin,
            status=row.status,
            exit_code=row.exit_code,
            stopped_by=row.stopped_by,
            started_at=row.started_at,
            due_at=None if is_service(row.command) else row.due_at,
            ended_at=row.ended_at,
            waking=row.status != "running"
            and row.told_at is None
            and row.task_id not in waiting_for_user,
            report=reports[row.task_id],
            epoch=None if is_service(row.command) else row.epoch,
            epochs=row.epochs,
            variant_id=row.variant_id,
            run_id=row.run_id,
            gpus=list(row.gpus),
            gpu_name=row.gpu_name,
            points=row.points,
            analysing=row.analysing,
            trend=row.trend,
            trend_metric=row.trend_metric,
            best_step=row.best_step,
            best_value=row.best_value,
            after_best=row.after_best,
        )
        for row in rows
    ]


async def _mine(
    request: Request, ctx: TenantContext, command_id: UUID
) -> tuple[PostgresBackgroundStore, BackgroundCommand]:
    store = PostgresBackgroundStore(await identity_database(request))
    row = await store.get(ctx, command_id)
    if row is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Command unavailable", status_code=404)
    return store, row


async def _ask(
    request: Request, ctx: TenantContext, row: BackgroundCommand, op: str, **args: JsonValue
) -> dict[str, JsonValue] | None:
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
    ids: IdSource = request.app.state.device_ids
    if links is None:
        return None
    try:
        reply = await links.invoke(
            ctx.user_id,
            row.device_id,
            op,
            {"id": str(row.id), **args},
            run_id=ids(),
            timeout_s=_ASK_S,
        )
    except (DeviceUnavailable, TimeoutError):
        return None
    return reply.data if reply.ok and isinstance(reply.data, dict) else None


@router.get("", responses=_ERRORS)
async def list_background(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    conversation_id: Annotated[UUID | None, Query()] = None,
    scope: Annotated[str | None, Query(max_length=512)] = None,
) -> list[BackgroundReply]:
    """Of one chat, what runs now. Of one project, also what ended lately. Yours only."""
    response.headers["Cache-Control"] = "no-store"
    if (conversation_id is None) == (scope is None):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Name one chat or one project", status_code=422
        )
    ctx, db = principal.tenant(), await identity_database(request)
    store = PostgresBackgroundStore(db)
    rows = (
        await store.of_chat(ctx, conversation_id)
        if conversation_id is not None
        # The worker that starts the runs is none of them; the queue shows it as its device.
        else [r for r in await store.of_project(ctx, scope or "") if not is_service(r.command)]
    )
    return await _replies(db, request.app.state.device_clock, ctx, rows)


@router.get("/{command_id}/log", responses=_ERRORS)
async def background_log(
    command_id: UUID, request: Request, response: Response, principal: BrowserPrincipal
) -> BackgroundLog:
    """The end of the log, from the device when it answers."""
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    _, row = await _mine(request, ctx, command_id)
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
    access = PostgresDeviceAccessStore(
        await identity_database(request), request.app.state.device_clock
    )
    reader = LogReader(links, access, request.app.state.device_ids) if links else None
    text = await reader.tail(ctx, row) if reader else None
    if text is not None:
        return BackgroundLog(text=text, live=True, status=row.status)
    return BackgroundLog(text=row.log_tail or "", live=False, status=row.status)


@router.post(
    "/{command_id}/stop", openapi_extra={"x-mantle-idempotent": False}, responses=_STOP_ERRORS
)
async def stop_background(
    command_id: UUID,
    request: Request,
    principal: BrowserPrincipal,
    analyse: Annotated[bool, Query()] = False,
) -> BackgroundReply:
    """Ends it with everything it started. Its bot is told that you stopped it, and with
    ``analyse`` looks at what the run gave. A script that uses the SDK gets a minute to save its
    state; asked again, it is ended at once."""
    ctx = principal.tenant()
    store, row = await _mine(request, ctx, command_id)
    if row.status != "running":
        raise MantleError(ErrorCode.STATE_CONFLICT, "The command is over", status_code=409)
    clock: Clock = request.app.state.device_clock
    await store.stopping(ctx, row.id, "user", analyse=analyse)
    grace = 0 if row.stopped_by == "user" else GRACE_S
    state = await _ask(request, ctx, row, "background.stop", grace_s=grace, reason="所有者停止")
    if state is None:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "The device did not answer", status_code=503
        )
    if ending := ending_of(state):
        db, now = await identity_database(request), await store.get(ctx, row.id)
        log = PostgresEventLog(db, clock)
        runs = Runs(PostgresRunInfoStore(db, log), PostgresResearchStore(db, log), clock.now)
        with suppress(ResearchNotFound, RunNotFound):
            await say_who_stopped(runs, ctx, now or row)
        await store.finish(ctx, row.id, ending, clock.now())
    wake = getattr(request.app.state, "background_wake", None)
    if wake is not None:
        wake.set()
    db = await identity_database(request)
    current = await store.get(ctx, row.id)
    return (await _replies(db, clock, ctx, [current or row]))[0]
