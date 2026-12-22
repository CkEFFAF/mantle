"""Everything the device cards show, in one request (spec 0014 §2.4)."""

import asyncio
import csv
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.settings import Settings
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.device_activity import PostgresDeviceActivity
from mantle.substrate.device_activity_protocol import DeviceWork, WorkKind, WorkState
from mantle.substrate.devices_protocol import Device
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.paths import PostgresPathStore
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.shares_protocol import SharedDevice

from ..authentication import BrowserPrincipal, identity_database
from ..conditional import tagged
from .devices import (
    _READ_ERRORS,
    DeviceReply,
    RegistryDependency,
    SharedDeviceReply,
    _get_device,
    _summary,
)
from .network import LinkView, NodeView, device_views, topology
from .sharing import ShareStoreDependency

router = APIRouter(prefix="/v1/devices", tags=["devices"])
_PAGE = 100
_MOST = 500
_OFFLINE = timedelta(seconds=180)
_CERTIFICATE = timedelta(days=14)
_LOAD_FRESH = timedelta(seconds=8)
_LOAD_TIMEOUT_S = 5.0
_CARDS_FRESH = timedelta(seconds=30)
_NVIDIA_SMI = (
    "nvidia-smi",
    "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
    "--format=csv,noheader,nounits",
)
_SAMPLE = timedelta(minutes=2)

type Health = Literal["online", "unstable", "offline"]


class GpuModel(BaseModel):
    model: str
    vram_gb: float | None


class InventorySummary(BaseModel):
    family: str | None = None
    os_version: str | None = None
    architecture: str | None = None
    gpus: list[GpuModel] = []
    ram_bytes: int | None = None
    cpu_model: str | None = None
    agents: list[str] = []


class WorkView(BaseModel):
    id: UUID
    kind: WorkKind
    title: str
    state: WorkState
    started_at: datetime
    ended_at: datetime | None
    error_code: str | None


class LinkChangeView(BaseModel):
    at: datetime
    online: bool


class DeviceActivity(BaseModel):
    items: list[WorkView]
    connections: list[LinkChangeView]


class DeviceCard(BaseModel):
    device: DeviceReply | SharedDeviceReply
    health: Health
    flags: list[Literal["cert_expiring"]]
    route: NodeView | None
    links: list[LinkView]
    inventory_summary: InventorySummary | None
    current_job: WorkView | None = None


class GpuLoad(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int = Field(ge=0, le=255)
    name: str = Field(default="", max_length=256)
    util_pct: int | None = Field(default=None, ge=0, le=100)
    mem_used_mb: int | None = Field(default=None, ge=0)
    mem_total_mb: int | None = Field(default=None, ge=0)
    temp_c: int | None = None


class DeviceLoad(BaseModel):
    """What the device client measured. The device wrote it, so it is checked and bounded."""

    model_config = ConfigDict(extra="ignore")
    cpu_pct: int | None = Field(default=None, ge=0, le=100)
    mem_used_bytes: int | None = Field(default=None, ge=0, lt=2**53)
    mem_total_bytes: int | None = Field(default=None, ge=0, lt=2**53)
    disk_used_bytes: int | None = Field(default=None, ge=0, lt=2**53)
    disk_total_bytes: int | None = Field(default=None, ge=0, lt=2**53)
    gpus: list[GpuLoad] = Field(default_factory=list, max_length=64)


class Pulse(BaseModel):
    id: UUID
    name: str
    health: Health
    measured: bool
    """False when the client is too old to report how busy the device is."""
    load: DeviceLoad | None
    gpu_models: list[str]
    job: str | None


class Pulses(BaseModel):
    items: list[Pulse]


class DeviceOverview(BaseModel):
    items: list[DeviceCard]


def _text(value: object) -> str | None:
    return value.strip()[:200] or None if isinstance(value, str) else None


def _size(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if 0 < value < 2**53 else None


def summarize(data: JsonObject, excluded: tuple[str, ...]) -> InventorySummary:
    """Only what a card needs. The device wrote this, so nothing about its shape is assumed."""

    def part(key: str) -> dict[str, object]:
        found = None if key in excluded else data.get(key)
        return dict(found) if isinstance(found, dict) else {}

    system, processor = part("system"), part("processor_memory")
    gpus = part("accelerators").get("gpus")
    agents = part("agents_models")
    ram = _size(processor.get("ram_bytes"))
    return InventorySummary(
        family=_text(system.get("family")),
        os_version=_text(system.get("version")),
        architecture=_text(system.get("architecture")),
        gpus=[
            GpuModel(model=model, vram_gb=_size(row.get("vram_gb")))
            for row in (gpus if isinstance(gpus, list) else [])[:32]
            if isinstance(row, dict) and (model := _text(row.get("model")))
        ],
        ram_bytes=None if ram is None else int(ram),
        cpu_model=_text(processor.get("model")),
        agents=[name for name in ("claude", "codex", "ollama") if agents.get(name) is True],
    )


def work_view(work: DeviceWork) -> WorkView:
    return WorkView(
        id=work.id,
        kind=work.kind,
        title=work.title[:200],
        state=work.state,
        started_at=work.started_at,
        ended_at=work.ended_at,
        error_code=work.error_code,
    )


def health(device: Device | SharedDevice, now: datetime, heartbeat_s: float) -> Health:
    if device.status != "online" or device.last_seen_at is None:
        return "offline"
    if isinstance(device, Device) and device.revoked_at is not None:
        return "offline"
    silent = now - device.last_seen_at
    if silent < timedelta(seconds=heartbeat_s * 3):
        return "online"
    return "unstable" if silent <= _OFFLINE else "offline"


async def visible_devices(
    principal: Principal,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    now: datetime,
) -> tuple[list[Device], list[SharedDevice]]:
    """Own and shared devices, without revoked ones."""
    tenant = principal.tenant()
    own: list[Device] = []
    before: UUID | None = None
    while len(own) < _MOST:
        page = await store.list_devices(tenant, limit=_PAGE, before=before)
        own += page
        if len(page) < _PAGE:
            break
        before = page[-1].id
    shared: list[SharedDevice] = []
    before = None
    while len(shared) < _MOST:
        batch = await shares.shared_devices(tenant, now, limit=_PAGE, before=before)
        shared += batch
        if len(batch) < _PAGE:
            break
        before = batch[-1].id
    return [row for row in own if row.revoked_at is None], shared


@router.get("/overview", responses=_READ_ERRORS, response_model=DeviceOverview)
async def device_overview(
    request: Request,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> Response:
    clock: Clock = request.app.state.device_clock
    config: Settings = request.app.state.device_settings
    now = clock.now()
    own, shared = await visible_devices(principal, store, shares, now)
    database = await identity_database(request)
    running = await PostgresDeviceActivity(database).running(principal.tenant())
    graph = topology(
        request,
        principal.tenant(),
        device_views(request, principal.tenant(), own),
        await PostgresPathStore(database).links(principal.tenant()),
    )
    routes = {node.id: node for node in graph.devices}
    cards = []
    rows: list[Device | SharedDevice] = [*own, *shared]
    for row in rows:
        mine = isinstance(row, Device)
        summary = None
        # The store returns a shared device's inventory only with `device.manage`.
        if row.inventory is not None and row.excluded is not None:
            summary = summarize(row.inventory, row.excluded)
        expiring = isinstance(row, Device) and row.cert_expires_at - now <= _CERTIFICATE
        cards.append(
            DeviceCard(
                device=_summary(row, request),
                health=health(row, now, config.device_heartbeat_s),
                flags=["cert_expiring"] if expiring else [],
                route=routes.get(row.id) if mine else None,
                links=[link for link in graph.links if mine and link.from_device == row.id],
                inventory_summary=summary,
                current_job=work_view(running[row.id]) if mine and row.id in running else None,
            )
        )
    body = DeviceOverview(items=cards)
    # A steady heartbeat is not a change: only its age matters, and only once it is late.
    basis = body.model_dump(mode="json")
    for card in basis["items"]:
        if card["health"] == "online":
            card["device"].pop("last_seen_at", None)
        for link in card["links"]:
            link.pop("last_probe_at", None)
    return tagged(request, body, basis)


def read_nvidia_smi(text: str) -> list[GpuLoad]:
    """One card per line; a card that says ``[N/A]`` about something is kept without it."""
    found = []
    for row in csv.reader(text[-20_000:].splitlines(), skipinitialspace=True):
        if len(row) != 6 or not row[0].isdigit():
            continue
        util, used, total, temp = (int(x) if x.isdigit() else None for x in row[2:])
        with suppress(ValidationError):
            found.append(
                GpuLoad(
                    index=int(row[0]),
                    name=row[1][:256],
                    util_pct=util,
                    mem_used_mb=used,
                    mem_total_mb=total,
                    temp_c=temp,
                )
            )
    return found[:64]


class LoadReader:
    """Asks devices how busy they are, at most once every few seconds however many tabs watch."""

    def __init__(self, links: DeviceLinks, clock: Clock, ids: IdSource) -> None:
        self._links, self._clock, self._ids = links, clock, ids
        self._held: dict[UUID, tuple[datetime, DeviceLoad | None]] = {}
        self._asking: dict[UUID, asyncio.Task[DeviceLoad | None]] = {}
        self._folders: dict[UUID, str | None] = {}

    async def _cards(self, owner: UUID, device: UUID) -> DeviceLoad | None:
        """Clients before 0.2.2 cannot report their load, but they can run ``nvidia-smi``.

        The command is fixed. It needs a folder the owner allowed, only as a place to start in.
        """
        if device not in self._folders:
            info = await self._links.invoke(
                owner, device, "system.info", {}, run_id=self._ids(), timeout_s=_LOAD_TIMEOUT_S
            )
            allowed = info.data.get("allowed") if isinstance(info.data, dict) else None
            first = allowed[0] if isinstance(allowed, list) and allowed else None
            self._folders[device] = first if isinstance(first, str) else None
        folder = self._folders[device]
        if folder is None:
            return None
        reply = await self._links.invoke(
            owner,
            device,
            "shell.exec",
            {"argv": [*_NVIDIA_SMI], "cwd": folder, "timeout_s": 4},
            run_id=self._ids(),
            timeout_s=_LOAD_TIMEOUT_S,
        )
        if not reply.ok or not isinstance(reply.data, dict) or reply.data.get("exit_code") != 0:
            self._folders.pop(device, None)
            return None
        cards = read_nvidia_smi(str(reply.data.get("stdout_tail") or ""))
        return DeviceLoad(gpus=cards) if cards else None

    async def _ask(self, owner: UUID, device: UUID, *, direct: bool) -> DeviceLoad | None:
        load: DeviceLoad | None
        try:
            if direct:
                reply = await self._links.invoke(
                    owner,
                    device,
                    "system.status",
                    {},
                    run_id=self._ids(),
                    timeout_s=_LOAD_TIMEOUT_S,
                )
                load = DeviceLoad.model_validate(reply.data) if reply.ok else None
            else:
                load = await self._cards(owner, device)
        except (DeviceUnavailable, TimeoutError, ValidationError):
            load = None
        self._held[device] = (self._clock.now(), load)
        return load

    async def read(self, owner: UUID, device: UUID, *, direct: bool = True) -> DeviceLoad | None:
        held = self._held.get(device)
        if held is not None and self._clock.now() - held[0] < (
            _LOAD_FRESH if direct else _CARDS_FRESH
        ):
            return held[1]
        task = self._asking.get(device)
        if task is None:
            task = self._asking[device] = asyncio.create_task(
                self._ask(owner, device, direct=direct)
            )
            task.add_done_callback(lambda _: self._asking.pop(device, None))
        return await asyncio.shield(task)


def _reader(request: Request) -> LoadReader | None:
    links = getattr(request.app.state, "device_links", None)
    if links is None:
        return None
    found: LoadReader | None = getattr(request.app.state, "device_loads", None)
    if found is None:
        state = request.app.state
        found = state.device_loads = LoadReader(links, state.device_clock, state.device_ids)
    return found


@router.get("/pulse", responses=_READ_ERRORS)
async def device_pulse(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> Pulses:
    """How the owner's devices are doing right now, for the sidebar."""
    response.headers["Cache-Control"] = "no-store"
    clock: Clock = request.app.state.device_clock
    config: Settings = request.app.state.device_settings
    now, tenant = clock.now(), principal.tenant()
    own, _ = await visible_devices(principal, store, shares, now)
    database = await identity_database(request)
    running, samples = await asyncio.gather(
        PostgresDeviceActivity(database).running(tenant),
        PostgresQueueStore(database, PostgresEventLog(database, clock)).gpus(tenant),
    )
    reader = _reader(request)
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)

    async def pulse(row: Device) -> Pulse:
        state = health(row, now, config.device_heartbeat_s)
        features = links.online(tenant.user_id, row.id) if links else None
        measured = features is not None and "system.status.v1" in features
        excluded = row.excluded or ()
        known = summarize(row.inventory or {}, tuple(excluded)).gpus
        nvidia = any("nvidia" in (g.model or "").lower() for g in known)
        load = None
        if reader is not None and (measured or (features and "shell" in features and nvidia)):
            load = await reader.read(tenant.user_id, row.id, direct=measured)
        if load is None:
            # A research worker on the device samples its GPUs even with an older client.
            fresh = [
                g
                for g in samples
                if g.device_id == row.id and g.sampled_at and now - g.sampled_at < _SAMPLE
            ]
            if fresh and state != "offline":
                load = DeviceLoad(
                    gpus=[
                        GpuLoad(
                            index=g.gpu_index,
                            name=g.name,
                            util_pct=g.util_pct,
                            mem_used_mb=g.mem_used_mb,
                            mem_total_mb=g.mem_total_mb,
                            temp_c=g.temp_c,
                        )
                        for g in fresh
                    ]
                )
        if load is not None and excluded:
            hidden: dict[str, object] = {}
            if "accelerators" in excluded:
                hidden["gpus"] = []
            if "processor_memory" in excluded:
                hidden |= dict.fromkeys(("cpu_pct", "mem_used_bytes", "mem_total_bytes"))
            if "storage" in excluded:
                hidden |= dict.fromkeys(("disk_used_bytes", "disk_total_bytes"))
            load = load.model_copy(update=hidden)
        return Pulse(
            id=row.id,
            name=row.name,
            health=state,
            measured=measured,
            load=load,
            gpu_models=[g.model for g in known],
            job=running[row.id].title[:120] if row.id in running else None,
        )

    return Pulses(items=list(await asyncio.gather(*(pulse(row) for row in own))))


@router.get("/{device_id}/activity", responses=_READ_ERRORS)
async def device_activity(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
) -> DeviceActivity:
    """The owner's latest work on one device. Shared devices keep their guests' own job list."""
    await _get_device(store, principal, device_id)
    activity = PostgresDeviceActivity(await identity_database(request))
    tenant = principal.tenant()
    response.headers["Cache-Control"] = "no-store"
    return DeviceActivity(
        items=[work_view(row) for row in await activity.recent(tenant, device_id)],
        connections=[
            LinkChangeView(at=row.at, online=row.online)
            for row in await activity.link_changes(tenant, device_id)
        ],
    )
