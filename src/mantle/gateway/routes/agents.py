"""Agent inventory for a device's owner. Never return command lines or external session IDs."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.agents_protocol import Adapter, Tier
from mantle.substrate.database import Database

from ..authentication import BrowserPrincipal, identity_database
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
