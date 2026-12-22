"""Counts behind the marks in the settings navigation (spec 0014 §2.4)."""

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.models.limits import period_bounds
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.devices_protocol import Device
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.providers import PostgresProviderStore
from mantle.substrate.shares_protocol import SharedDevice
from mantle.substrate.usage import PostgresUsageStore

from ..authentication import BrowserPrincipal, identity_database
from ..conditional import tagged
from .device_overview import health, visible_devices
from .devices import _READ_ERRORS, RegistryDependency
from .sharing import ShareStoreDependency

router = APIRouter(prefix="/v1/settings", tags=["settings"])


class SettingsSummary(BaseModel):
    devices_online: int
    devices_total: int
    model_accounts_invalid: int
    channels_failing: int
    usage_pct: int | None


async def _usage(store: PostgresUsageStore, ctx: TenantContext, now: datetime) -> int | None:
    """How far the limit nearest its end is, in whole percent."""
    found = []
    for limit in await store.limits(ctx):
        bounds = period_bounds(limit.period, now, ZoneInfo("UTC"))
        if bounds is not None and limit.amount > 0:
            spent = await store.spent(ctx, limit.target, limit.unit, *bounds)
            found.append(int(spent * 100 / limit.amount))
    return max(found, default=None)


@router.get("/summary", responses=_READ_ERRORS, response_model=SettingsSummary)
async def settings_summary(
    request: Request,
    principal: BrowserPrincipal,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> Response:
    ctx = principal.tenant()
    clock: Clock = request.app.state.device_clock
    config: Settings = request.app.state.device_settings
    now = clock.now()
    own, shared = await visible_devices(principal, store, shares, now)
    devices: list[Device | SharedDevice] = [*own, *shared]
    db = await identity_database(request)
    events = PostgresEventLog(db, clock)
    accounts = await PostgresProviderStore(db, events).list_accounts(ctx)
    channels = await PostgresChannelStore(db, events).list_channels(ctx)
    return tagged(
        request,
        SettingsSummary(
            devices_online=sum(
                health(row, now, config.device_heartbeat_s) != "offline" for row in devices
            ),
            devices_total=len(devices),
            model_accounts_invalid=sum(row.status == "invalid" for row in accounts),
            channels_failing=sum(row.enabled and row.last_result == "failed" for row in channels),
            usage_pct=await _usage(PostgresUsageStore(db, events), ctx, now),
        ),
    )
