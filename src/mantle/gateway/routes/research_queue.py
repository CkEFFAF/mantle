"""Experiment queue and GPU status over HTTP (m32 §3.2; R-05, R-06).

People reorder in the browser (``PUT /queue/order``, 409 ``queue_changed`` with the latest queue).
The queue worker on the user's own device uses a token with ``experiments.write`` to report GPU
samples, claim work and confirm start and end.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.research.placement import Host
from mantle.research.planning import REPLAN
from mantle.research.queue import LOST, Outcome, Place, Queues, Waiting, outcome
from mantle.research.runs import Runs
from mantle.runtime.epochs import epochs_of, gpus_of
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_automation import PostgresAutomationStore
from mantle.substrate.research_automation_protocol import OWNER_DECIDES, WRITES_COUNT
from mantle.substrate.research_events_protocol import Event
from mantle.substrate.research_lookup_protocol import safe_text
from mantle.substrate.research_protocol import (
    SIDE_TAG,
    InvalidResearch,
    ResearchConflict,
    ResearchNotFound,
    check_scope,
)
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import (
    MAX_SPARE,
    GpuStatus,
    InvalidQueue,
    ItemState,
    Mode,
    Queue,
    QueueChanged,
    QueueItem,
    QueueNotFound,
    Training,
)
from mantle.substrate.research_runs import PostgresRunInfoStore

from ..authentication import CurrentPrincipal, identity_database, require_grant
from ..job_relay import JobRelay, Part, Way
from .research import authorize_research_project, check_scope_owner

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The queue changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CourseReply(_Body):
    way: Literal["up", "flat", "down"]
    metric: str
    best_step: int
    best_value: float
    after_best: int


class ItemReply(_Body):
    epoch: int | None = None
    epochs: int | None = None
    epochs_usual: bool = False
    """``epochs`` is not from this run but what the project's latest runs have."""
    gpu_indexes: list[int] = Field(default_factory=list)
    course: CourseReply | None = None
    remaining_seconds: int | None = None
    wait_seconds: int | None = None
    waiting: Waiting | None = None
    """Why a queued item has not started."""
    outcome: Outcome | None = None
    exit_code: int | None = None
    id: UUID
    scope_id: str
    variant_id: UUID
    command: str
    workdir: str
    rank: int
    state: ItemState
    resources: dict[str, Any]
    env: dict[str, Any]
    submitted_by: dict[str, Any]
    submitted_at: datetime | None
    device_id: UUID | None
    started_at: datetime | None
    ended_at: datetime | None
    run_id: UUID | None
    note: str
    version: int


class DeviceReply(_Body):
    device_id: UUID
    name: str | None = None
    online: bool
    """Its worker reported within the last three minutes."""
    gpus: int
    free: int
    spare_gpus: int = 0
    """Cards the queue leaves to other people."""
    others: int = 0
    """Cards other people work on now."""


class QueueReply(_Body):
    scope_id: str
    revision: int
    backfill: bool
    held: bool
    held_reason: str
    allowed_devices: list[UUID]
    devices: list[DeviceReply]
    running: list[ItemReply]
    queued: list[ItemReply]
    recent: list[ItemReply]


class ReplyTo(_Body):
    conversation_id: UUID
    bot_id: UUID


class CodeSpec(_Body):
    repo: str = Field(min_length=1, max_length=120)
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")


type Workdir = Annotated[str, Field(min_length=1, max_length=1024)]


class SubmitBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    variant_id: UUID
    command: str = Field(min_length=1, max_length=4000)
    workdir: str = Field(min_length=1, max_length=1024)
    mode: Mode | None = None
    """``auto`` (default: an empty card when there is one, else part of one), ``exclusive`` or ``cpu``."""
    gpus: int | None = Field(default=None, ge=0, le=16)
    """One card unless given; none in ``cpu`` mode."""
    min_mem_gb: float = Field(default=0, ge=0, le=1024)
    gpu_mem_gb: float | None = Field(default=None, gt=0, le=1024)
    """GPU memory it needs on each card. Without it the item waits for an empty card."""
    max_per_card: int | None = Field(default=None, ge=1, le=16)
    """``auto``: how many may sit on one card (2 unless given)."""
    cpus: float | None = Field(default=None, gt=0, le=1024)
    ram_gb: float | None = Field(default=None, gt=0, le=16384)
    reason: str | None = Field(default=None, max_length=300)
    """What these numbers rest on."""
    estimated_seconds: int | None = Field(default=None, strict=True, ge=1, le=2**31 - 1)
    device_id: UUID | None = None
    """Where ``workdir`` is. It may run on every device it is ready on, see ``workdirs``."""
    workdirs: dict[UUID, Workdir] = Field(default_factory=dict, max_length=16)
    """Its folder on other devices where the code is ready too."""
    only: bool = False
    """Run it on ``device_id`` and nowhere else."""
    env: dict[str, str] = Field(default_factory=dict, max_length=32)
    reply_to: ReplyTo | None = None
    code: CodeSpec | None = None
    """Run this commit of a registered repository; ``workdir`` is then relative to its root."""
    """The chat and bot to report back to when the run ends (m32 §4.18)."""


class NeedsBody(_Body):
    """Only the fields given change; ``null`` takes a value away."""

    mode: Mode | None = None
    gpus: int | None = Field(default=None, ge=0, le=16)
    min_mem_gb: float | None = Field(default=None, ge=0, le=1024)
    gpu_mem_gb: float | None = Field(default=None, gt=0, le=1024)
    max_per_card: int | None = Field(default=None, ge=1, le=16)
    cpus: float | None = Field(default=None, gt=0, le=1024)
    ram_gb: float | None = Field(default=None, gt=0, le=16384)
    estimated_seconds: int | None = Field(default=None, strict=True, ge=1, le=2**31 - 1)
    device_id: UUID | None = None
    """Run it there and nowhere else; ``null``: wherever it is ready."""
    workdirs: dict[UUID, Workdir | None] | None = Field(default=None, max_length=16)
    """Devices where its code is ready, with the folder there; ``null`` takes one away."""
    reason: str | None = Field(default=None, max_length=300)


class CardLeft(_Body):
    index: int
    total_gb: float
    free_gb: float
    util_pct: int
    sharers: int
    taken_whole: bool
    others: int = 0
    """Processes of other people on it."""


class RoomReply(_Body):
    """What a device has left for runs that state their needs."""

    device_id: UUID
    cards: list[CardLeft]
    threads: int | None
    cpus_left: float | None
    ram_gb: float | None
    ram_left_gb: float | None
    spare_gpus: int = 0


class SpareBody(_Body):
    spare_gpus: int = Field(ge=0, le=MAX_SPARE)


class OrderBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    revision: int = Field(ge=0)
    item_ids: list[UUID] = Field(max_length=500)


class SettingsBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    backfill: bool = False
    allowed_devices: list[UUID] = Field(default_factory=list, max_length=32)


class GpuSample(_Body):
    index: int = Field(ge=0, le=63)
    name: str = Field(default="", max_length=120)
    uuid: str = Field(default="", max_length=120)
    util_pct: int = Field(ge=0, le=100)
    mem_used_mb: int = Field(ge=0)
    mem_total_mb: int = Field(ge=0)
    temp_c: int | None = None
    processes: list[dict[str, Any]] = Field(default_factory=list, max_length=64)


class GpuBody(_Body):
    gpus: list[GpuSample] = Field(max_length=64)


class GpuReply(_Body):
    device_id: UUID
    index: int
    name: str
    uuid: str
    util_pct: int
    mem_used_mb: int
    mem_total_mb: int
    temp_c: int | None
    processes: list[dict[str, Any]]
    idle: bool
    sampled_at: datetime | None


class ClaimBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    device_id: UUID
    running: list[UUID] | None = Field(default=None, max_length=64)
    """The items this worker runs. Older workers leave it out."""


class ClaimReply(_Body):
    item: ItemReply | None
    gpus: list[int] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class StartedBody(_Body):
    run_id: UUID | None = None


class FailedBody(_Body):
    note: str = Field(default="", max_length=2000)


class FinishedBody(_Body):
    exit_code: int
    run_id: UUID | None = None


_LATELY = timedelta(minutes=2)


async def read_hosts(request: Request, ctx: TenantContext, devices: set[UUID]) -> dict[UUID, Host]:
    """CPU threads and memory: the size from the device's inventory, what is free from a reading.

    A device that keeps this part of its inventory to itself is left out.
    """
    from ..device_loads import way
    from .device_overview import load_reader
    from .devices import registry

    store, reader = await registry(request), load_reader(request)
    links = getattr(request.app.state, "device_links", None)
    found: dict[UUID, Host] = {}
    for device_id in devices:
        row = await store.get(ctx, device_id)
        if row is None or "processor_memory" in (row.excluded or ()):
            continue
        part = (row.inventory or {}).get("processor_memory")
        size: dict[str, Any] = part if isinstance(part, dict) else {}
        threads, ram = size.get("threads"), size.get("ram_bytes")
        free = None
        if reader is not None and links is not None:
            features = links.online(ctx.user_id, device_id)
            if way(features, row) == "status":
                reading = await reader.read(ctx.user_id, device_id, wait_s=2)
                load, at = (reading.load, reading.taken) if reading else (None, None)
                if (
                    load is not None
                    and at is not None
                    and request.app.state.device_clock.now() - at <= _LATELY
                    and load.mem_total_bytes is not None
                    and load.mem_used_bytes is not None
                ):
                    free = (load.mem_total_bytes - load.mem_used_bytes) / 2**30
        found[device_id] = Host(
            threads if isinstance(threads, int) else None,
            ram / 2**30 if isinstance(ram, int) else None,
            free,
        )
    return found


async def queues(request: Request) -> Queues:
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    ids: IdSource = request.app.state.research_ids
    archive = PostgresResearchStore(database, log)
    runs = Runs(PostgresRunInfoStore(database, log), archive, clock.now)
    queue_store = PostgresQueueStore(database, log)

    async def changed(ctx: TenantContext, variant_id: UUID) -> None:
        queued = any(
            i.variant_id == variant_id
            for i in await queue_store.items(ctx, None, states=("queued",))
        )
        try:
            await runs.refresh_variant(ctx, variant_id, queued=queued)
        except (ResearchNotFound, ResearchConflict):
            return

    async def hosts(ctx: TenantContext, devices: set[UUID]) -> dict[UUID, Host]:
        return await read_hosts(request, ctx, devices)

    return Queues(
        queue_store,
        archive,
        ids,
        clock.now,
        runs=runs.store,
        variant_changed=changed,
        hosts=hosts,
    )


Service = Annotated[Queues, Depends(queues)]


async def device_names(
    request: Request,
) -> Callable[[TenantContext, UUID], Awaitable[str | None]]:
    from .devices import registry

    store = await registry(request)

    async def name_of(ctx: TenantContext, device_id: UUID) -> str | None:
        row = await store.get(ctx, device_id)
        return row.name if row is not None else None

    return name_of


DeviceNames = Annotated[
    Callable[[TenantContext, UUID], Awaitable[str | None]], Depends(device_names)
]


def _gpus_of(i: QueueItem) -> list[int]:
    """The cards it was given, or those its own command names when it asked for none."""
    given = i.resources.get("assigned")
    if isinstance(given, list) and given:
        return [n for n in given if type(n) is int]
    return [*gpus_of(i.command)]


def _item(
    i: QueueItem,
    estimate: int | None = None,
    waiting: Waiting | None = None,
    training: Training | None = None,
) -> ItemReply:
    ended = outcome(i)
    t = training if training is not None and training.done is not None else None
    stated = (t.total or epochs_of(i.command)) if t else None
    total = stated or (t.usual if t else None)
    fits = t is not None and t.done is not None and total is not None and total >= t.done
    return ItemReply(
        epoch=t.done if t else None,
        epochs=total if fits else None,
        epochs_usual=fits and not stated,
        gpu_indexes=_gpus_of(i) if i.state == "running" else [],
        course=CourseReply.model_validate(i.course) if t and i.course else None,
        waiting=waiting,
        outcome=ended[0] if ended else None,
        exit_code=ended[1] if ended else None,
        remaining_seconds=estimate if i.state == "running" else None,
        wait_seconds=estimate if i.state == "queued" else None,
        id=i.id,
        scope_id=i.scope_id,
        variant_id=i.variant_id,
        command=i.command,
        workdir=i.workdir,
        rank=i.rank,
        state=i.state,
        resources=dict(i.resources),
        env=dict(i.env),
        submitted_by=dict(i.submitted_by),
        submitted_at=i.submitted_at,
        device_id=i.device_id,
        started_at=i.started_at,
        ended_at=i.ended_at,
        run_id=i.run_id,
        note=i.note,
        version=i.version,
    )


def _gpu(g: GpuStatus) -> GpuReply:
    return GpuReply(
        device_id=g.device_id,
        index=g.gpu_index,
        name=g.name,
        uuid=g.uuid,
        util_pct=g.util_pct,
        mem_used_mb=g.mem_used_mb,
        mem_total_mb=g.mem_total_mb,
        temp_c=g.temp_c,
        processes=[dict(p) for p in g.processes],
        idle=g.idle_samples >= 2,
        sampled_at=g.sampled_at,
    )


async def _side(service: Queues, ctx: TenantContext, scope: str) -> set[UUID]:
    """Variants that stand for side jobs, not for experiments."""
    return {
        variant.id
        for idea in await service.archive.ideas(ctx, scope)
        if SIDE_TAG in idea.tags
        for variant in await service.archive.variants(ctx, idea.id)
    }


def _place(p: Place) -> DeviceReply:
    return DeviceReply(
        device_id=p.device_id,
        online=p.online,
        gpus=p.gpus,
        free=p.free,
        spare_gpus=p.spare,
        others=p.others,
    )


async def _view(service: Queues, ctx: TenantContext, scope: str) -> QueueReply:
    queue = await service.store.queue(ctx, scope)
    live = await service.store.items(ctx, scope)
    trainings = {t.item_id: t for t in await service.store.trainings(ctx, scope)}
    try:
        estimates = await service.estimates(ctx, queue, live)
        queued = [i for i in live if i.state == "queued"]
        places, why = await service.overview(ctx, queue, queued)
    except (InvalidResearch, QueueNotFound) as error:
        _fail(error)
    recent = await service.store.items(ctx, scope, states=("done", "cancelled", "failed_to_start"))
    recent.sort(key=lambda i: i.ended_at or i.submitted_at or datetime.min, reverse=True)
    # Many small side jobs must not push the experiments out.
    side = await _side(service, ctx, scope)
    kept = {i.id for i in [i for i in recent if i.variant_id not in side][:20]}
    kept |= {i.id for i in [i for i in recent if i.variant_id in side][:20]}
    return QueueReply(
        scope_id=scope,
        revision=queue.revision,
        backfill=queue.backfill,
        held=queue.held,
        held_reason=queue.held_reason,
        allowed_devices=list(queue.allowed_devices),
        devices=[_place(p) for p in places],
        running=[
            _item(i, estimates.get(i.id), training=trainings.get(i.id))
            for i in live
            if i.state in ("running", "dispatching")
        ],
        queued=[_item(i, estimates.get(i.id), why.get(i.id)) for i in queued],
        recent=[_item(i) for i in recent if i.id in kept],
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, QueueChanged):
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "The queue changed",
            status_code=409,
            details={"reason": "queue_changed", "revision": error.revision},
        ) from None
    if isinstance(error, InvalidQueue | InvalidResearch):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (QueueNotFound, QueueChanged, InvalidQueue, InvalidResearch, ResearchNotFound)


@router.get("/queue", responses=_ERRORS)
async def get_queue(
    request: Request,
    principal: SdkReader,
    service: Service,
    name_of: DeviceNames,
    response: Response,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> QueueReply:
    from .research_sync import reconcile_runs

    check_scope_owner(principal, scope)
    await reconcile_runs(request, principal.tenant())
    response.headers["Cache-Control"] = "no-store"
    view = await _view(service, principal.tenant(), scope)
    for device in view.devices:
        device.name = await name_of(principal.tenant(), device.device_id)
    return view


@router.get("/queue/room", responses=_ERRORS)
async def queue_room(
    principal: SdkReader,
    service: Service,
    response: Response,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> list[RoomReply]:
    """What each device that takes work has left, for whoever plans the waiting runs."""
    check_scope_owner(principal, scope)
    response.headers["Cache-Control"] = "no-store"
    try:
        spares = await service.left(principal.tenant(), scope)
    except _HANDLED as error:
        _fail(error)
    return [
        RoomReply(
            device_id=s.device_id,
            cards=[
                CardLeft(
                    index=seat.index,
                    total_gb=round(seat.total_gb, 1),
                    free_gb=round(max(0.0, seat.free_gb), 1),
                    util_pct=card.util_pct,
                    sharers=seat.sharers,
                    taken_whole=seat.closed,
                    others=seat.others,
                )
                for card, seat in zip(s.cards, s.room.seats, strict=True)
            ],
            threads=s.room.host.threads,
            cpus_left=s.room.cpus,
            ram_gb=s.room.host.ram_gb,
            ram_left_gb=s.room.ram_gb,
            spare_gpus=s.room.spare,
        )
        for s in spares
    ]


@router.patch("/queue", openapi_extra=_WRITE, responses=_ERRORS)
async def queue_settings(body: SettingsBody, principal: SdkWriter, service: Service) -> QueueReply:
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, body.scope)
        await service.store.set_queue(
            ctx, Queue(body.scope, 0, body.backfill, tuple(body.allowed_devices))
        )
    except _HANDLED as error:
        _fail(error)
    return await _view(service, ctx, body.scope)


@router.patch(
    "/queue/devices/{device_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS
)
async def device_spare(
    device_id: UUID, body: SpareBody, principal: SdkWriter, service: Service
) -> None:
    """How many cards of a machine every queue of this account leaves to other people."""
    try:
        await service.store.set_spare_gpus(principal.tenant(), device_id, body.spare_gpus)
    except _HANDLED as error:
        _fail(error)


@router.post("/queue/items", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def submit(
    request: Request,
    body: SubmitBody,
    principal: CurrentPrincipal,
    service: Service,
) -> ItemReply:
    await authorize_research_project(
        request, principal, GrantOperation.EXPERIMENTS_WRITE, body.scope
    )
    gpus = body.gpus if body.gpus is not None else 0 if body.mode == "cpu" else 1
    resources: dict[str, Any] = {"gpus": gpus, "min_mem_gb": body.min_mem_gb}
    given = body.model_dump(
        include={"mode", "gpu_mem_gb", "max_per_card", "cpus", "ram_gb", "reason"}
    )
    resources |= {key: value for key, value in given.items() if value is not None}
    if body.estimated_seconds is not None:
        resources["estimated_seconds"] = body.estimated_seconds
    ready = {str(device): path for device, path in body.workdirs.items()}
    if body.device_id is not None and body.code is None:
        ready[str(body.device_id)] = body.workdir
    if ready:
        resources["workdirs"] = ready
    if body.device_id is not None and (body.only or body.code is not None):
        resources["device_id"] = str(body.device_id)
    if body.code is not None:
        resources["code"] = {"repo": body.code.repo, "commit": body.code.commit}
    try:
        item, _ = await service.submit(
            principal.tenant(),
            body.scope,
            body.variant_id,
            body.command,
            body.workdir,
            resources=resources,
            env=dict(body.env),
            submitted_by=(
                {
                    "kind": "sdk",
                    "conversation_id": str(body.reply_to.conversation_id),
                    "bot_id": str(body.reply_to.bot_id),
                }
                if body.reply_to
                else {"kind": "sdk"}
            ),
        )
    except _HANDLED as error:
        _fail(error)
    return _item(item)


@router.put("/queue/order", openapi_extra=_WRITE, responses=_ERRORS)
async def reorder(body: OrderBody, principal: SdkWriter, service: Service) -> QueueReply:
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, body.scope)
        await service.store.reorder(ctx, body.scope, body.revision, body.item_ids)
    except QueueChanged as error:
        # A conflict response must not echo command lines, environment values or notes.
        queued = await service.store.items(ctx, body.scope, states=("queued",))
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "The queue changed",
            status_code=409,
            details={
                "reason": "queue_changed",
                "revision": error.revision,
                "queue": {
                    "queued": [{"id": str(item.id), "rank": item.rank} for item in queued],
                },
            },
        ) from None
    except _HANDLED as error:
        _fail(error)
    return await _view(service, ctx, body.scope)


@router.delete("/queue/items/{item_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def cancel(item_id: UUID, principal: SdkWriter, service: Service) -> Response:
    try:
        await service.cancel(principal.tenant(), item_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.patch("/queue/items/{item_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def edit(item_id: UUID, body: NeedsBody, principal: SdkWriter, service: Service) -> ItemReply:
    """Change what a waiting item needs. It keeps its place in the queue."""
    changes = body.model_dump(mode="json", exclude_unset=True)
    try:
        return _item(await service.edit(principal.tenant(), item_id, changes))
    except _HANDLED as error:
        _fail(error)


@router.post("/queue/items/{item_id}/requeue", openapi_extra=_WRITE, responses=_ERRORS)
async def requeue(item_id: UUID, principal: SdkWriter, service: Service) -> ItemReply:
    """Put an item that is over back at the end, with the same command and needs."""
    ctx = principal.tenant()
    try:
        item = await service.store.get_item(ctx, item_id)
        if item.state not in ("done", "cancelled", "failed_to_start"):
            raise QueueChanged((await service.store.queue(ctx, item.scope_id)).revision)
        return _item(await service.requeue(ctx, item_id))
    except _HANDLED as error:
        _fail(error)


def job_relay(request: Request) -> JobRelay:
    relay: JobRelay | None = getattr(request.app.state, "job_relay", None)
    if relay is None:
        relay = request.app.state.job_relay = JobRelay()
    return relay


Relay = Annotated[JobRelay, Depends(job_relay)]
Seq = Annotated[int, Path(ge=0, le=100_000)]


class PartBody(_Body):
    data: str = Field(max_length=1_400_000, pattern=r"^[A-Za-z0-9+/]*={0,2}$")
    """Base64 of up to 1 MiB."""
    last: bool = False


class PartReply(_Body):
    data: str | None
    """Nothing: not there yet, ask again."""
    last: bool = False


async def _side_job(service: Queues, principal: Principal, item_id: UUID) -> QueueItem:
    try:
        item = await service.store.get_item(principal.tenant(), item_id)
    except _HANDLED as error:
        _fail(error)
    check_scope_owner(principal, item.scope_id)
    if "MANTLE_JOB_N" not in item.env:
        _fail(QueueNotFound())
    return item


@router.put(
    "/queue/items/{item_id}/parts/{way}/{seq}",
    status_code=204,
    openapi_extra=_WRITE,
    responses=_ERRORS,
)
async def send_part(
    item_id: UUID,
    way: Way,
    seq: Seq,
    body: PartBody,
    principal: SdkWriter,
    service: Service,
    relay: Relay,
) -> Response:
    """One part of a file, for the side job or from it. It is passed on and not stored."""
    item = await _side_job(service, principal, item_id)
    ready = item.state in ("running", "dispatching") and await relay.put(
        (principal.tenant().user_id, item_id, way), seq, Part(body.data, body.last)
    )
    if not ready:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "The other end is not ready",
            status_code=409,
            details={"reason": "not_ready", "state": item.state},
        )
    return Response(status_code=204)


@router.post("/queue/items/{item_id}/parts/{way}/{seq}", openapi_extra=_WRITE, responses=_ERRORS)
async def take_part(
    item_id: UUID, way: Way, seq: Seq, principal: SdkWriter, service: Service, relay: Relay
) -> PartReply:
    """The next part. Asking for it says that the ones before it arrived."""
    await _side_job(service, principal, item_id)
    part = await relay.get((principal.tenant().user_id, item_id, way), seq)
    return PartReply(data=None) if part is None else PartReply(data=part.data, last=part.last)


@router.get("/gpus", responses=_ERRORS)
async def gpus(
    principal: SdkReader,
    service: Service,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
) -> list[GpuReply]:
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    allowed = (await service.store.queue(ctx, scope)).allowed_devices if scope else ()
    return [_gpu(g) for g in await service.store.gpus(ctx, allowed or None)]


@router.post("/queue/devices/{device_id}/gpus", openapi_extra=_WRITE, responses=_ERRORS)
async def report_gpus(
    device_id: UUID, body: GpuBody, principal: SdkWriter, service: Service
) -> list[GpuReply]:
    samples = [
        GpuStatus(
            device_id,
            g.index,
            g.name,
            g.uuid,
            g.util_pct,
            g.mem_used_mb,
            g.mem_total_mb,
            g.temp_c,
            tuple(
                {
                    k: p[k]
                    for k in ("os_user", "mem_mb", "run_id")
                    if k in p and isinstance(p[k], str | int)
                }
                for p in g.processes
            ),
        )
        for g in body.gpus
    ]
    try:
        return [_gpu(g) for g in await service.report(principal.tenant(), device_id, samples)]
    except _HANDLED as error:
        _fail(error)


@router.post("/queue/claim", openapi_extra=_WRITE, responses=_ERRORS)
async def claim(
    request: Request, body: ClaimBody, principal: SdkWriter, service: Service
) -> ClaimReply:
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    try:
        gone = (
            await service.lost(ctx, body.scope, body.device_id, set(body.running))
            if body.running is not None
            else []
        )
        got = await service.claim(ctx, body.scope, body.device_id)
    except _HANDLED as error:
        _fail(error)
    for item in gone:
        if item.run_id is not None:
            await _close_after_exit(request, ctx, item, None)
        await report_back(request, ctx, item, None if item.run_id else LOST)
    if got is None:
        return ClaimReply(item=None)
    return ClaimReply(item=_item(got.item), gpus=list(got.gpus), env=got.env)


@router.post("/queue/items/{item_id}/started", openapi_extra=_WRITE, responses=_ERRORS)
async def started(
    item_id: UUID, body: StartedBody, principal: SdkWriter, service: Service
) -> ItemReply:
    try:
        return _item(await service.started(principal.tenant(), item_id, body.run_id))
    except _HANDLED as error:
        _fail(error)


@router.post("/queue/items/{item_id}/failed", openapi_extra=_WRITE, responses=_ERRORS)
async def failed(
    request: Request, item_id: UUID, body: FailedBody, principal: SdkWriter, service: Service
) -> ItemReply:
    try:
        item = await service.failed_to_start(principal.tenant(), item_id, body.note)
    except _HANDLED as error:
        _fail(error)
    await report_back(request, principal.tenant(), item, f"没能启动：{body.note or '原因未知'}")
    return _item(item)


@router.post("/queue/items/{item_id}/finished", openapi_extra=_WRITE, responses=_ERRORS)
async def finished(
    request: Request, item_id: UUID, body: FinishedBody, principal: SdkWriter, service: Service
) -> ItemReply:
    ctx = principal.tenant()
    try:
        item = await service.finished(ctx, item_id, body.exit_code, body.run_id)
    except _HANDLED as error:
        _fail(error)
    if item.run_id is not None:
        await _close_after_exit(request, ctx, item, body.exit_code)
    await report_back(request, ctx, item, None, exit_code=body.exit_code)
    return _item(item)


async def _close_after_exit(
    request: Request, ctx: TenantContext, item: QueueItem, exit_code: int | None
) -> None:
    """The process is gone: if the script never ended its run (no SDK, crash, kill), end it here so
    the run, the experiment and the variant all agree. Reason: a delivered stop request decides
    stopped_by_user / rule / bot; exit 0 = finished; killed by a signal = crashed; otherwise failed."""
    import logging

    from mantle.research.runs import Runs
    from mantle.substrate.experiments import PostgresExperimentStore
    from mantle.substrate.experiments_protocol import ExperimentChanges, ExperimentStatus
    from mantle.substrate.research_auto import PostgresAutoStore
    from mantle.substrate.research_runs_protocol import EndReason

    run_id = item.run_id
    if run_id is None:
        return
    try:
        database = await identity_database(request)
        clock: Clock = request.app.state.research_clock
        log = PostgresEventLog(database, clock)
        runs = Runs(
            PostgresRunInfoStore(database, log), PostgresResearchStore(database, log), clock.now
        )
        info = await runs.store.get(ctx, run_id)
        if info.queue_item_id != item.id or info.variant_id != item.variant_id:
            return
        variant = await runs.archive.get_variant(ctx, item.variant_id)
        if (await runs.archive.get_idea(ctx, variant.idea_id)).scope_id != item.scope_id:
            return
        stops = [
            s
            for s in await PostgresAutoStore(database).stops(
                ctx, scope_id=item.scope_id, states=("delivered",)
            )
            if s.queue_item_id == item.id
            and s.scope_id == item.scope_id
            and s.run_id in (None, run_id)
            and s.device_id in (None, item.device_id)
            and item.started_at is not None
            and s.created_at is not None
            and item.started_at <= s.created_at
        ]
        reason: EndReason
        status: ExperimentStatus
        rule_id: UUID | None = None
        if stops:
            who = str(stops[0].requested_by.get("kind"))
            reason = (
                "stopped_by_rule"
                if who == "rule"
                else "stopped_by_bot"
                if who == "bot"
                else "stopped_by_user"
            )
            note = stops[0].reason
            raw = stops[0].requested_by.get("id")
            if reason == "stopped_by_rule" and isinstance(raw, str):
                rule_id = UUID(raw)
        elif exit_code is None:
            reason, note = "crashed", LOST
        elif exit_code == 0:
            reason, note = "finished", "进程正常退出"
        elif exit_code < 0 or exit_code in (137, 143):
            reason, note = "crashed", f"进程被信号结束（退出码 {exit_code}）"
        else:
            reason, note = "failed", f"进程异常退出（退出码 {exit_code}）"
        experiments = PostgresExperimentStore(database)
        run = await experiments.get(ctx, run_id)
        if run is None:
            return
        if run.status != "running":
            await runs.close_from_experiment(ctx, run_id, run.status)
            return
        ended = await runs.end(ctx, run_id, reason, note, stop_rule_id=rule_id)
        # A script may have recorded its explicit reason but failed its final PATCH.
        status = (
            "crashed"
            if ended.end_reason == "crashed"
            else "failed"
            if ended.end_reason == "failed"
            else "finished"
        )
        await experiments.update(ctx, run_id, ExperimentChanges(status=status), clock.now())
    except Exception:  # noqa: BLE001 - the queue state is already recorded; never fail the worker's report
        logging.getLogger("mantle.research.sync").warning(
            "Closing the run after process exit failed"
        )


async def ask_back(request: Request, ctx: TenantContext, event: Event) -> None:
    """A script outside Mantle's own commands wants something judged (0026 §4). Its words are
    outside text, so the bot reads them on the run. Best effort, like ``report_back``."""
    import logging

    from mantle.research.automation import Look

    from ..research_automation import build_automations

    if event.run_id is None:
        return
    try:
        database = await identity_database(request)
        state = request.app.state
        log = PostgresEventLog(database, state.research_clock)
        archive = PostgresResearchStore(database, log)
        info = await PostgresRunInfoStore(database, log).get(ctx, event.run_id)
        if info.variant_id is None:
            return
        variant = await archive.get_variant(ctx, info.variant_id)
        idea = await archive.get_idea(ctx, variant.idea_id)
        if idea.scope_id != event.scope_id:
            return
        origin: dict[str, Any] = {}
        if info.queue_item_id is not None:
            item = await PostgresQueueStore(database, log).get_item(ctx, info.queue_item_id)
            origin = dict(item.submitted_by)
        look = Look(
            event.run_id,
            f"{idea.slug}/{variant.slug}",
            f"ask:{event.id}",
            "训练代码请你判断，原话在这个运行的事件里",
            submitted_by=origin,
        )
        service = build_automations(database, state.research_clock, state.research_ids)
        if await service.look(ctx, idea.scope_id, [look]):
            state.supervision_run_wake.set()
    except Exception:  # noqa: BLE001 - the event is recorded either way
        logging.getLogger("mantle.research.sync").warning("Waking a bot for a training failed")


_REASONS = {
    "finished": "完成",
    "failed": "失败",
    "crashed": "崩溃",
    "stopped_by_user": "手动停止",
    "stopped_by_rule": "止损停止",
    "stopped_by_bot": "Bot 停止",
}


async def report_back(
    request: Request,
    ctx: TenantContext,
    item: QueueItem,
    problem: str | None,
    *,
    exit_code: int | None = None,
) -> None:
    """Continue in the chat that submitted the run (m32 §4.18): post the outcome and hand the bot
    the record digest so it can analyse the result and continue by the project manual.
    Best effort: the queue state is already recorded, so a missing chat or bot only skips it."""
    import logging

    from .daily_tasks import hand_to_bot
    from .research_records import records

    origin = item.submitted_by
    try:
        conversation_id = UUID(str(origin.get("conversation_id")))
        bot_id = UUID(str(origin.get("bot_id")))
    except ValueError:
        return
    try:
        database = await identity_database(request)
        clock: Clock = request.app.state.research_clock
        log = PostgresEventLog(database, clock)
        archive = PostgresResearchStore(database, log)
        variant = await archive.get_variant(ctx, item.variant_id)
        idea = await archive.get_idea(ctx, variant.idea_id)
        if idea.scope_id != item.scope_id:
            return
        outcome = problem
        if outcome is None and item.run_id is not None:
            info = await PostgresRunInfoStore(database, log).get(ctx, item.run_id)
            label = _REASONS.get(str(info.end_reason), str(info.end_reason or "结束"))
            outcome = label + (f"：{info.end_note}" if info.end_note else "")
        if outcome is None:
            outcome = f"进程退出（退出码 {exit_code}）"
        service = await records(request)
        # The SDK supplies the reply identifiers. Recheck the current project and
        # every participant before copying any experiment data into the chat.
        await service.check_discussion(ctx, idea, bot_id, conversation_id)
        outcome = safe_text(outcome)[:400] or "请在实验记录中查看结果"
        brief = await service.digest(ctx, idea.id, variant.id)
        run = f"运行 {item.run_id}" if item.run_id else "未创建运行"
        text = (
            f"【实验结果自动回报】{idea.slug} / {variant.slug}：{outcome}（{run}）。\n"
            f"请读取实验记录（python -m mantle_sdk record show {idea.id} --variant {variant.id}），"
            "分析这次变化的原因，把分析写入 record notes，再按项目手册决定下一步。" + REPLAN
        )
        if (await PostgresAutomationStore(database).get(ctx)).high:
            text += WRITES_COUNT + OWNER_DECIDES
        await hand_to_bot(
            request,
            ctx,
            bot_id=bot_id,
            conversation_id=conversation_id,
            text=text,
            title=f"分析实验结果 {idea.slug}/{variant.slug}"[:200],
            brief=brief,
            source="research.run.report",
            machine=True,
            since=item.submitted_at,
        )
    except Exception:  # noqa: BLE001 - reporting back must never fail the worker's report
        logging.getLogger("mantle.research.sync").warning("Reporting a run back to its chat failed")
