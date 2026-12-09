"""Combine device snapshots and derive capability advertisements."""

import hmac
from collections.abc import Mapping
from datetime import datetime

from mantle_protocol import InventoryPayload, inventory_digest
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.substrate.devices_protocol import CapabilityAd, Device, InventoryUpdate


def _category(data: JsonObject, name: str) -> Mapping[str, JsonValue]:
    value = data.get(name)
    return value if isinstance(value, dict) else {}


def capabilities(data: JsonObject, now: datetime) -> tuple[CapabilityAd, ...]:
    def ad(name: str, attrs: JsonObject | None = None) -> CapabilityAd:
        return CapabilityAd(name, 1, attrs or {}, {"mode": "ask"}, "ok", now)

    ads = [ad("files.read"), ad("shell.exec")]
    environment = _category(data, "environment")
    containers: list[JsonValue] = [name for name in ("docker", "podman") if environment.get(name)]
    available = _category(data, "accelerators").get("gpus")
    gpus: list[JsonValue] = []
    if isinstance(available, list):
        for gpu in available:
            if isinstance(gpu, dict) and str(gpu.get("vendor", "")).casefold() in {"nvidia", "amd"}:
                gpus.append(
                    {
                        key: value
                        for key, value in gpu.items()
                        if key in {"vendor", "model", "vram_gb", "cuda", "rocm"}
                    }
                )
    if gpus or containers:
        ads.append(ad("compute.job", {"gpus": gpus, "containers": containers}))
    if environment.get("slurm"):
        ads.append(ad("scheduler.slurm"))
    if _category(data, "display_power").get("desktop") is True:
        ads.append(ad("desktop.view"))
    return tuple(sorted(ads, key=lambda item: item.capability))


def apply_report(device: Device, report: InventoryPayload, now: datetime) -> InventoryUpdate:
    excluded = tuple(sorted(report.excluded))
    data: JsonObject = (
        {}
        if report.full
        else {name: value for name, value in device.inventory.items() if name not in excluded}
    )
    for name, section in report.data.items():
        data[name] = section
    digest = inventory_digest(data, excluded)
    if not hmac.compare_digest(digest.hex(), report.hash):
        raise ValueError("Inventory digest does not match the resulting snapshot")
    return InventoryUpdate(data, digest, excluded, capabilities(data, now))
