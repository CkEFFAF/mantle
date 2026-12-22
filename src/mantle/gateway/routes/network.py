"""Device topology and explicitly user-initiated SSH links (M6-03)."""

import re
from dataclasses import asdict
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.fabric.paths import SERVER, Edge, best_path
from mantle.runtime.devices import DeviceOffline, DeviceView
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.devices_protocol import Device, EnrollmentHints, EnrollmentRelay
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.paths import PostgresPathStore
from mantle.substrate.paths_protocol import LinkConflict, LinkMissing, LinkStatus, PathLink

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from ..device_work import LinkBridge, bridge
from ..relay_keeper import Blocked, RelayKeeper
from .devices import enrollment_service

router = APIRouter(prefix="/v1/devices", tags=["network"])
_WRITE = {"x-mantle-idempotent": False}


class LinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$", max_length=63)
    to_device: UUID | None = None
    kind: Literal["ssh"] = "ssh"


class LinkView(BaseModel):
    id: UUID
    from_device: UUID
    to_device: UUID | None
    alias: str
    kind: str
    created_at: datetime
    status: LinkStatus
    last_probe_at: datetime | None
    rtt_ms: float | None
    bandwidth_mbps: float | None
    blocked: Blocked | None = None


class NodeView(BaseModel):
    id: UUID
    name: str
    online: bool
    relay: bool
    path: list[UUID]


class GraphView(BaseModel):
    devices: list[NodeView]
    links: list[LinkView]


def _missing() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Device link unavailable", status_code=404)


def _conflict() -> MantleError:
    return MantleError(ErrorCode.STATE_CONFLICT, "Device link conflict", status_code=409)


async def _source(
    request: Request, ctx: TenantContext, device: UUID
) -> tuple[LinkBridge, DeviceView]:
    found = await bridge(request)
    row = await found.owned(ctx, device)
    if row is None:
        raise _missing()
    return found, row


async def _owned(request: Request, ctx: TenantContext) -> dict[UUID, DeviceView]:
    db = await identity_database(request)
    registry = PostgresDeviceRegistry(db, PostgresEventLog(db, request.app.state.work_clock))
    cursor = None
    views: dict[UUID, DeviceView] = {}
    while True:
        page = await registry.list_devices(ctx, limit=100, before=cursor)
        views |= device_views(request, ctx, page)
        if len(page) < 100:
            return views
        cursor = page[-1].id


def device_views(
    request: Request, ctx: TenantContext, devices: list[Device]
) -> dict[UUID, DeviceView]:
    sessions = getattr(request.app.state, "device_links", None)
    views: dict[UUID, DeviceView] = {}
    for device in devices:
        if device.revoked_at or device.owner_id != ctx.user_id:
            continue
        features = sessions.online(ctx.user_id, device.id) if sessions else None
        views[device.id] = DeviceView(
            device.id, device.name, features is not None, features or frozenset()
        )
    return views


def _target(row: PathLink, views: dict[UUID, DeviceView]) -> UUID | None:
    candidates = [
        v.id
        for v in views.values()
        if v.online
        and v.id != row.from_device
        and {f for f in v.features if f.startswith("via.")} == {"via." + row.id.hex}
        and row.to_device == v.id
    ]
    return candidates[0] if len(candidates) == 1 else None


def _graph(
    views: dict[UUID, DeviceView], links: list[PathLink], confirmed: set[UUID] | None = None
) -> GraphView:
    edges = [
        Edge(SERVER, v.id, 0, 1)
        for v in views.values()
        if v.online and not any(f.startswith("via.") for f in v.features)
    ]
    result = []
    for row in links:
        source = views.get(row.from_device)
        target = _target(row, views)
        link = LinkView(**asdict(row))
        if not source or not source.online:
            link.status = "unavailable"
        elif (
            target
            and (confirmed is None or row.id in confirmed)
            and row.last_probe_at
            and row.status == "online"
            and "relay.v1" in source.features
        ):
            link.status = "online"
            link.to_device = target
            edges.append(Edge(row.from_device, target, row.rtt_ms or 1, row.bandwidth_mbps or 1))
        elif row.status != "pending":
            link.status = "unavailable"
        result.append(link)
    nodes = []
    for v in views.values():
        route = best_path(edges, SERVER, v.id)
        nodes.append(
            NodeView(
                id=v.id,
                name=v.name,
                online=v.online,
                relay="relay.v1" in v.features,
                path=list(route.nodes[1:]) if route else [],
            )
        )
    return GraphView(devices=nodes, links=result)


@router.get("/graph")
async def graph(request: Request, principal: BrowserPrincipal) -> GraphView:
    ctx = principal.tenant()
    views = await _owned(request, ctx)
    rows = await PostgresPathStore(await identity_database(request)).links(ctx)
    return topology(request, ctx, views, rows)


def topology(
    request: Request, ctx: TenantContext, views: dict[UUID, DeviceView], rows: list[PathLink]
) -> GraphView:
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
    verified = {
        r.id
        for r in rows
        if r.to_device
        and r.last_probe_at
        and links
        and links.confirmed(ctx.user_id, r.from_device, r.to_device, r.id, r.last_probe_at)
    }
    graph = _graph(views, rows, verified)
    keeper: RelayKeeper | None = getattr(request.app.state, "relay_keeper", None)
    for link in graph.links:
        if keeper and link.status == "unavailable":
            link.blocked = keeper.blocked(link.id)
    return graph


@router.post("/{device_id}/links", status_code=201, openapi_extra=_WRITE)
async def add_link(
    device_id: UUID, body: LinkBody, request: Request, principal: RecentPrincipal
) -> LinkView:
    ctx = principal.tenant()
    await _source(request, ctx, device_id)
    store = PostgresPathStore(await identity_database(request))
    link = PathLink(
        request.app.state.work_ids(),
        device_id,
        body.to_device,
        body.kind,
        body.alias,
        request.app.state.work_clock.now(),
    )
    try:
        return LinkView(**asdict(await store.add(ctx, link)))
    except LinkMissing:
        raise _missing() from None
    except LinkConflict:
        raise _conflict() from None


async def _find(
    request: Request, ctx: TenantContext, device: UUID, link: UUID
) -> tuple[PostgresPathStore, PathLink]:
    store = PostgresPathStore(await identity_database(request))
    for row in await store.links(ctx):
        if row.id == link and row.from_device == device:
            return store, row
    raise _missing()


async def _call(request: Request, ctx: TenantContext, row: PathLink, action: str) -> bool:
    found, source = await _source(request, ctx, row.from_device)
    if not source.online or "relay.v1" not in source.features:
        raise DeviceOffline
    if action == "open" and not row.to_device:
        raise _conflict()
    if action != "close" and (not row.to_device or not await found.owned(ctx, row.to_device)):
        raise _missing()
    result = await found.invoke(
        ctx,
        row.from_device,
        "relay." + action,
        {"link": str(row.id), "alias": row.alias, "target": str(row.to_device)},
        run_id=request.app.state.work_ids(),
        timeout_s=15,
    )
    if not result.ok:
        if result.error_code == "forbidden":
            raise MantleError(
                ErrorCode.FORBIDDEN, "This relay is not allowed locally", status_code=403
            )
        raise DeviceOffline
    return isinstance(result.data, dict) and result.data.get("active") is True


class RelayInvitation(BaseModel):
    server: str
    token: str = Field(repr=False)
    expires_at: datetime
    port: int


@router.post(
    "/{device_id}/links/{link_id}/enrollment",
    status_code=201,
    openapi_extra={**_WRITE, "x-mantle-step-up": True},
)
async def invite_target(
    device_id: UUID, link_id: UUID, request: Request, response: Response, principal: RecentPrincipal
) -> RelayInvitation:
    """Start an enrollment-only forward. The SSH relay never receives the token."""
    ctx = principal.tenant()
    async with request.app.state.path_locks[link_id.int % 64]:
        _, row = await _find(request, ctx, device_id, link_id)
        if row.kind != "ssh" or row.to_device is not None:
            raise _conflict()
        found, source = await _source(request, ctx, device_id)
        issue = await enrollment_service(request)
        unavailable = MantleError(
            ErrorCode.DEVICE_UNAVAILABLE, "Enrollment forward unavailable", status_code=503
        )
        server: str | None = request.app.state.device_settings.public_url
        if not server or not re.fullmatch(
            r"https://(?:[A-Za-z0-9.-]+|\[[A-Fa-f0-9:]+\])(?::[0-9]+)?", server
        ):
            raise unavailable
        if not source.online or not {"relay.v1", "relay.enroll.v1"} <= source.features:
            raise unavailable
        try:
            outcome = await found.invoke(
                ctx,
                device_id,
                "relay.enroll",
                {"link": str(row.id), "alias": row.alias},
                run_id=request.app.state.work_ids(),
                timeout_s=15,
            )
        except (DeviceOffline, DeviceUnavailable, TimeoutError):
            raise unavailable from None
        if not outcome.ok and outcome.error_code == "forbidden":
            raise MantleError(
                ErrorCode.FORBIDDEN, "Prepare this link on the relay first", status_code=403
            )
        port = outcome.data.get("port") if isinstance(outcome.data, dict) else None
        if not outcome.ok or type(port) is not int or not 1024 <= port <= 65535:
            raise unavailable
        invitation = await issue.issue(
            ctx, EnrollmentHints(relay=EnrollmentRelay(device_id, link_id)), 15
        )
        response.headers["Cache-Control"] = "private, no-store"
        return RelayInvitation(
            server=server, token=invitation.token, expires_at=invitation.expires_at, port=port
        )


@router.post("/{device_id}/links/{link_id}/{action}", openapi_extra=_WRITE)
async def connect_link(
    device_id: UUID,
    link_id: UUID,
    action: Literal["connect", "probe"],
    request: Request,
    principal: RecentPrincipal,
) -> LinkView:
    async with request.app.state.path_locks[link_id.int % 64]:
        return await _operate(request, principal.tenant(), device_id, link_id, action)


async def _operate(
    request: Request, ctx: TenantContext, device_id: UUID, link_id: UUID, action: str
) -> LinkView:
    store, row = await _find(request, ctx, device_id, link_id)
    now = request.app.state.work_clock.now()
    rtt = None
    rate = None
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
    source = links.connection(ctx.user_id, device_id) if links else None
    current = None
    target = None
    status: LinkStatus = "unavailable"
    try:
        active = await _call(request, ctx, row, "open" if action == "connect" else action)
        if active:
            status = "pending"
            target = _target(row, await _owned(request, ctx))
            if links and target and source:
                current = next(
                    (
                        d
                        for d in links.routed()
                        if d.target == target and d.link == row.id and d.owner == ctx.user_id
                    ),
                    None,
                )
                if current:
                    rtt = await links.route_rtt(current)
                    rate = current.mbps
                    status = "online"
    except (DeviceOffline, DeviceUnavailable, TimeoutError):
        status = "unavailable"
    try:
        saved = await store.probe(ctx, row.id, target, status, now, rtt, rate)
        view = LinkView(**asdict(saved))
        if (
            links
            and current
            and source
            and status == "online"
            and not links.confirm(current, device_id, source, now)
        ):
            view.status = "unavailable"
        return view
    except LinkMissing:
        raise _missing() from None
    except LinkConflict:
        raise _conflict() from None


@router.delete("/{device_id}/links/{link_id}", status_code=204, openapi_extra=_WRITE)
async def remove_link(
    device_id: UUID, link_id: UUID, request: Request, principal: RecentPrincipal
) -> Response:
    async with request.app.state.path_locks[link_id.int % 64]:
        return await _remove(request, principal.tenant(), device_id, link_id)


async def _remove(request: Request, ctx: TenantContext, device_id: UUID, link_id: UUID) -> Response:
    store, row = await _find(request, ctx, device_id, link_id)
    found = await bridge(request)
    source = await found.owned(ctx, device_id)
    if source and source.online and "relay.v1" in source.features:
        try:
            await _call(request, ctx, row, "close")
        except DeviceOffline:
            raise MantleError(
                ErrorCode.DEVICE_UNAVAILABLE, "Relay did not confirm closure", status_code=503
            ) from None
    try:
        await store.remove(ctx, row.id)
    except LinkMissing:
        raise _missing() from None
    return Response(status_code=204)
