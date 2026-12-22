"""Everything the device cards show, in one request (spec 0014 §2.4)."""

from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from mantle.core.principal import Principal
from mantle.core.protocol import Clock, JsonObject
from mantle.core.settings import Settings
from mantle.substrate.device_activity import PostgresDeviceActivity
from mantle.substrate.device_activity_protocol import DeviceWork, WorkKind, WorkState
from mantle.substrate.devices_protocol import Device
from mantle.substrate.paths import PostgresPathStore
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
