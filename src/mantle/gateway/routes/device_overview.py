"""Everything the device cards show, in one request (spec 0014 §2.4)."""

import asyncio
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel

from mantle.core.principal import Principal
from mantle.core.protocol import Clock, JsonObject
from mantle.core.settings import Settings
from mantle.fabric.links import DeviceLinks
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.device_activity import PostgresDeviceActivity
from mantle.substrate.device_activity_protocol import DeviceWork, WorkKind, WorkState
from mantle.substrate.devices_protocol import Device
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.paths import PostgresPathStore
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.shares_protocol import SharedDevice

from ..agent_quotas import (
    QUOTA_FEATURE,
    QuotaTrouble,
    QuotaWindow,
    quota_reader,
    usual_folder,
)
from ..authentication import BrowserPrincipal, identity_database
from ..conditional import tagged
from ..device_loads import STATUS_FEATURE, DeviceLoad, GpuLoad, LoadReader, Trouble, way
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
_SAMPLE = timedelta(minutes=2)

type Health = Literal["online", "unstable", "offline"]


class GpuModel(BaseModel):
    model: str
    vram_gb: float | None


_ADMIN: tuple[Literal["root", "sudo", "none", "unsupported"], ...] = (
    "root",
    "sudo",
    "none",
    "unsupported",
)


class InventorySummary(BaseModel):
    family: str | None = None
    os_version: str | None = None
    architecture: str | None = None
    gpus: list[GpuModel] = []
    ram_bytes: int | None = None
    cpu_model: str | None = None
    agents: list[str] = []
    admin: Literal["root", "sudo", "none", "unsupported"] | None = None
    """What the client's own account may do there. Older clients do not say."""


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


class Pulse(BaseModel):
    id: UUID
    name: str
    family: str | None = None
    health: Health
    measured: bool
    """False when the client is too old to report how busy the device is."""
    load: DeviceLoad | None
    load_at: datetime | None = None
    load_error: Trouble | None = None
    """Why the last attempt gave nothing new; an earlier ``load`` may still be there."""
    pending: bool = False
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
        admin=_admin(system.get("admin")),
    )


def _admin(value: object) -> Literal["root", "sudo", "none", "unsupported"] | None:
    for known in _ADMIN:
        if value == known:
            return known
    return None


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


def load_reader(request: Request) -> LoadReader | None:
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
    fresh: Annotated[bool, Query()] = False,
) -> Pulses:
    """How busy the owner's devices were at the last reading; ``fresh`` asks for a new one."""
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
    reader = load_reader(request)
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)

    async def pulse(row: Device) -> Pulse:
        state = health(row, now, config.device_heartbeat_s)
        features = links.online(tenant.user_id, row.id) if links else None
        measured = features is not None and STATUS_FEATURE in features
        excluded = row.excluded or ()
        about = summarize(row.inventory or {}, tuple(excluded))
        how = way(features, row)
        reading = None
        if reader is not None and how is not None:
            reading = await reader.read(tenant.user_id, row.id, direct=how == "status", now=fresh)
        load, at = (reading.load, reading.taken) if reading else (None, None)
        if load is None:
            # A research worker on the device samples its GPUs even with an older client.
            sampled = [
                g
                for g in samples
                if g.device_id == row.id and g.sampled_at and now - g.sampled_at < _SAMPLE
            ]
            if sampled and state != "offline":
                at = min(g.sampled_at for g in sampled if g.sampled_at)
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
                        for g in sampled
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
            family=about.family,
            id=row.id,
            name=row.name,
            health=state,
            measured=measured,
            load=load,
            load_at=at,
            load_error=reading.trouble if reading else None,
            pending=reader is not None and reader.pending(row.id),
            gpu_models=[g.model for g in about.gpus],
            job=running[row.id].title[:120] if row.id in running else None,
        )

    return Pulses(items=list(await asyncio.gather(*(pulse(row) for row in own))))


class AgentQuota(BaseModel):
    """What one agent says about its plan; ``trouble`` tells why there is nothing newer."""

    device_id: UUID
    device: str
    agent: str
    windows: list[QuotaWindow] = []
    read_at: datetime | None = None
    trouble: QuotaTrouble | None = None
    pending: bool = False


class AgentQuotas(BaseModel):
    items: list[AgentQuota]


@router.get("/agent-quotas", responses=_READ_ERRORS)
async def agent_quotas(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    device_id: Annotated[UUID | None, Query()] = None,
    fresh: Annotated[bool, Query()] = False,
) -> AgentQuotas:
    """Plan usage of the agents on the owner's connected devices, or on one of them."""
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    links: DeviceLinks | None = getattr(state, "device_links", None)
    if links is None:
        return AgentQuotas(items=[])
    reader = quota_reader(state, links)
    tenant = principal.tenant()
    own, _ = await visible_devices(principal, store, shares, state.device_clock.now())
    database = await identity_database(request)
    installs = PostgresAgentStore(database)
    bots = await PostgresBotStore(
        database, PostgresEventLog(database, state.device_clock)
    ).list_bots(tenant)

    async def one(row: Device, agent: str, able: bool) -> AgentQuota:
        found = AgentQuota(device_id=row.id, device=row.name, agent=agent)
        if not able:
            found.trouble = "old_client"
            return found
        reading = await reader.read(
            tenant.user_id, row.id, agent, now=fresh, folder=usual_folder(bots, row.id, agent)
        )
        found.pending = reader.pending(row.id, agent)
        if reading is not None:
            found.windows, found.read_at = list(reading.windows), reading.taken
            found.trouble = reading.trouble
        return found

    wanted = []
    for row in own:
        features = links.online(tenant.user_id, row.id)
        if features is None or device_id not in (None, row.id):
            continue
        agents = {
            i.adapter
            for i in await installs.installs(tenant, row.id)
            if i.available and i.tier == "acp"
        }
        wanted += [one(row, agent, QUOTA_FEATURE in features) for agent in sorted(agents)]
    return AgentQuotas(items=list(await asyncio.gather(*wanted)))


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
