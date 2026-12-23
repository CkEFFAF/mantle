"""Agent inventory for a device's owner. Never return command lines or external session IDs."""

import asyncio
import base64
import hashlib
import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.agents_protocol import Adapter, Tier
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

from ..agent_models import MODELS_FEATURE, AgentModel, ModelReader
from ..agent_quotas import QuotaTrouble, usual_folder
from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from ..device_work import bridge

router = APIRouter(prefix="/v1/devices", tags=["agents"])


class Detected(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    adapter: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    tier: Tier
    available: bool
    version: str | None = Field(
        default=None, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.+_-]*$"
    )
    auth_status: Literal["unknown", "ok", "needs_login"] = "unknown"


class Discovery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[Detected] = Field(max_length=128)


class Installed(Detected):
    id: UUID
    detected_at: datetime


class SessionView(BaseModel):
    id: UUID
    run_id: UUID
    install_id: UUID
    status: str
    workspace: JsonObject
    usage: JsonObject
    started_at: datetime
    finished_at: datetime | None


class AgentInventory(BaseModel):
    items: list[Installed]
    sessions: list[SessionView]


async def refresh(
    links: DeviceLinks,
    database: Database,
    ctx: TenantContext,
    device: UUID,
    clock: Clock,
    ids: IdSource,
) -> None:
    features = links.online(ctx.user_id, device)
    if not features or "agents.v1" not in features:
        return
    now = clock.now()
    try:
        result = await links.invoke(
            ctx.user_id, device, "agent.catalog", {}, run_id=ids(), timeout_s=15
        )
        if not result.ok:
            return
        data = Discovery.model_validate(result.data)
    except (TimeoutError, DeviceUnavailable, ValidationError):
        return
    if len(set(i.adapter for i in data.items)) != len(data.items):
        return
    await PostgresAgentStore(database).refresh(
        ctx,
        device,
        [
            Adapter(ids(), i.adapter, i.tier, i.version, i.auth_status, i.available, now)
            for i in data.items
        ],
        now,
    )


@router.get("/{device_id}/agents")
async def agents(device_id: UUID, request: Request, principal: BrowserPrincipal) -> AgentInventory:
    ctx = principal.tenant()
    if not await (await bridge(request)).owned(ctx, device_id):
        raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)
    store = PostgresAgentStore(await identity_database(request))
    return AgentInventory(
        items=[
            Installed.model_validate(i, from_attributes=True)
            for i in await store.installs(ctx, device_id)
        ],
        sessions=[
            SessionView(
                id=s.id,
                run_id=s.run_id,
                install_id=s.install_id,
                status=s.status,
                workspace=s.workspace,
                usage=s.usage or {},
                started_at=s.started_at,
                finished_at=s.finished_at,
            )
            for s in await store.sessions(ctx, device_id)
        ],
    )


class AgentModels(BaseModel):
    """What an agent can answer with. ``trouble`` tells why there is nothing newer."""

    models: list[AgentModel] = []
    current: str = ""
    """The agent's own choice, used when the bot does not name one."""
    effort: str = ""
    read_at: datetime | None = None
    trouble: QuotaTrouble | None = None
    pending: bool = False


@router.get("/{device_id}/agents/{agent}/models")
async def agent_models(
    device_id: UUID,
    agent: Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")],
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    fresh: Annotated[bool, Query()] = False,
) -> AgentModels:
    """The models and thinking levels an agent on the owner's device offers."""
    response.headers["Cache-Control"] = "no-store"
    ctx, state = principal.tenant(), request.app.state
    if not await (await bridge(request)).owned(ctx, device_id):
        raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)
    database = await identity_database(request)
    installs = await PostgresAgentStore(database).installs(ctx, device_id)
    if not any(i.adapter == agent and i.tier == "acp" for i in installs):
        raise MantleError(ErrorCode.NOT_FOUND, "Agent unavailable", status_code=404)
    links: DeviceLinks | None = getattr(state, "device_links", None)
    features = links.online(ctx.user_id, device_id) if links else None
    if links is None or features is None:
        return AgentModels(trouble="unreachable")
    if MODELS_FEATURE not in features:
        return AgentModels(trouble="old_client")
    reader: ModelReader | None = getattr(state, "agent_models", None)
    if reader is None:
        reader = state.agent_models = ModelReader(links, state.device_clock, state.device_ids)
    bots = await PostgresBotStore(
        database, PostgresEventLog(database, state.device_clock)
    ).list_bots(ctx)
    folder = usual_folder(bots, device_id, agent)
    found = await reader.read(ctx.user_id, device_id, agent, now=fresh, folder=folder)
    pending = reader.pending(device_id, agent)
    if found is None:
        return AgentModels(pending=pending)
    return AgentModels(
        models=list(found.models),
        current=found.current,
        effort=found.effort,
        read_at=found.taken,
        trouble=found.trouble,
        pending=pending,
    )


_PATCH_BLOCK = 512 * 1024
_PATCH_LIMIT = 8 * 1024 * 1024
_downloading: set[UUID] = set()


def _unavailable() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Session patch unavailable", status_code=404)


async def _fetch_patch(
    links: DeviceLinks, ctx: TenantContext, device: UUID, key: UUID, digest: str
) -> bytes:
    # One gateway event loop owns the live link. Reserve the whole download, not each RPC.
    if device in _downloading:
        raise MantleError(ErrorCode.STATE_CONFLICT, "Patch request in progress", status_code=409)
    _downloading.add(device)
    try:
        return await _download_patch(links, ctx, device, key, digest)
    finally:
        _downloading.remove(device)


async def _download_patch(
    links: DeviceLinks, ctx: TenantContext, device: UUID, key: UUID, digest: str
) -> bytes:
    connection = links.connection(ctx.user_id, device)
    if connection is None or "agent.patch.v1" not in (links.online(ctx.user_id, device) or ()):
        raise _unavailable()
    result = bytearray()
    total = None
    try:
        async with asyncio.timeout(90):
            while total is None or len(result) < total:
                if links.connection(ctx.user_id, device) != connection:
                    raise _unavailable()
                reply = await links.invoke(
                    ctx.user_id,
                    device,
                    "agent.patch",
                    {"session_key": key.hex, "offset": len(result), "sha256": digest},
                    run_id=key,
                    timeout_s=15,
                )
                if not reply.ok or not isinstance(reply.data, dict):
                    raise _unavailable()
                size, offset, data = (
                    reply.data.get("size"),
                    reply.data.get("offset"),
                    reply.data.get("data"),
                )
                if (
                    type(size) is not int
                    or not 0 < size <= _PATCH_LIMIT
                    or (total is not None and size != total)
                    or type(offset) is not int
                    or offset != len(result)
                    or not isinstance(data, str)
                ):
                    raise _unavailable()
                total = size
                block = base64.b64decode(data, validate=True)
                if len(block) != min(_PATCH_BLOCK, total - offset):
                    raise _unavailable()
                result.extend(block)
    except (TimeoutError, DeviceUnavailable, ValueError):
        raise _unavailable() from None
    if (
        links.connection(ctx.user_id, device) != connection
        or hashlib.sha256(result).hexdigest() != digest
    ):
        raise _unavailable()
    return bytes(result)


@router.post(
    "/{device_id}/agents/sessions/{session_id}/patch",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
    openapi_extra={"x-mantle-idempotent": False},
)
async def session_patch(
    device_id: UUID, session_id: UUID, request: Request, principal: RecentPrincipal
) -> Response:
    """Return an owner's completed, digest-verified patch as untrusted data."""
    ctx = principal.tenant()
    devices = await bridge(request)
    if not await devices.owned(ctx, device_id):
        raise _unavailable()
    store = PostgresAgentStore(await identity_database(request))
    session = next((s for s in await store.sessions(ctx, device_id) if s.id == session_id), None)
    if (
        not session
        or session.status != "done"
        or session.workspace.get("patch") != session_id.hex + ".patch"
    ):
        raise _unavailable()
    digest = session.workspace.get("patch_sha256")
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
    if not links or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise _unavailable()
    data = await _fetch_patch(links, ctx, device_id, session_id, digest)
    if not await devices.owned(ctx, device_id):
        raise _unavailable()
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="mantle-{session_id.hex}.patch"',
        },
    )
