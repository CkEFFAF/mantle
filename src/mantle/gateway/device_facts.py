"""One line on each device's system, from what its client reported."""

from collections import Counter
from collections.abc import Mapping
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.devices import PostgresDeviceRegistry

from .routes.device_overview import InventorySummary, summarize

_FAMILY = {"linux": "Linux", "windows": "Windows", "darwin": "macOS"}


def describe(seen: InventorySummary) -> str:
    gpus = Counter(g.model + (f" {g.vram_gb:g} GB" if g.vram_gb else "") for g in seen.gpus)
    system = [_FAMILY.get(seen.family or "", seen.family), seen.os_version, seen.architecture]
    parts = (
        " ".join(part for part in system if part),
        seen.cpu_model,
        f"{seen.ram_bytes / 2**30:.0f} GB RAM" if seen.ram_bytes else None,
        *(f"{n} x {model}" for model, n in gpus.items()),
        f"agents: {', '.join(seen.agents)}" if seen.agents else None,
    )
    return "; ".join(part for part in parts if part)


async def device_facts(registry: PostgresDeviceRegistry, ctx: TenantContext) -> Mapping[UUID, str]:
    rows = await registry.list_devices(ctx, limit=100)
    return {
        row.id: describe(summarize(row.inventory, row.excluded or ()))
        for row in rows
        if row.revoked_at is None and row.inventory is not None
    }
