"""How busy the owner's devices are: asked now and then, and the last answer is kept.

A reading survives a failed attempt, together with the reason of that failure, so a page can show
when the numbers were taken and what stands in the way of newer ones.
"""

import asyncio
import csv
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.devices_protocol import Device

type Trouble = Literal["no_folder", "refused", "no_tool", "slow", "failed", "unreachable"]

STATUS_FEATURE = "system.status.v1"
_LOG = logging.getLogger(__name__)
_FRESH = timedelta(seconds=8)
_CARDS_FRESH = timedelta(seconds=60)
_AGAIN = timedelta(seconds=3)
_KEEP = timedelta(minutes=30)
_EVERY = timedelta(minutes=5)
# Without persistence mode the driver wakes every card first, which takes several seconds.
_TIMEOUT_S = 25.0
_NVIDIA_SMI = (
    "nvidia-smi",
    "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
    "--format=csv,noheader,nounits",
)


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


@dataclass(frozen=True, slots=True)
class Reading:
    asked: datetime
    load: DeviceLoad | None = None
    taken: datetime | None = None
    trouble: Trouble | None = None


class _Refused(Exception):
    def __init__(self, trouble: Trouble) -> None:
        self.trouble = trouble


def way(features: frozenset[str] | None, device: Device) -> Literal["status", "command"] | None:
    """How this device can be asked, if at all."""
    if features is None:
        return None
    if STATUS_FEATURE in features:
        return "status"
    excluded = device.excluded or ()
    part = None if "accelerators" in excluded else (device.inventory or {}).get("accelerators")
    gpus = part.get("gpus") if isinstance(part, dict) else None
    named = any(
        isinstance(row, dict) and "nvidia" in f"{row.get('vendor')} {row.get('model')}".lower()
        for row in (gpus if isinstance(gpus, list) else [])
    )
    return "command" if named and "shell" in features else None


class LoadReader:
    """Asks a device at most once at a time, however many tabs watch."""

    def __init__(self, links: DeviceLinks, clock: Clock, ids: IdSource) -> None:
        self._links, self._clock, self._ids = links, clock, ids
        self._held: dict[UUID, Reading] = {}
        self._asking: dict[UUID, asyncio.Task[None]] = {}
        self._folders: dict[UUID, str] = {}

    async def _invoke(self, owner: UUID, device: UUID, op: str, args: JsonObject) -> JsonObject:
        reply = await self._links.invoke(
            owner, device, op, args, run_id=self._ids(), timeout_s=_TIMEOUT_S
        )
        if reply.ok and isinstance(reply.data, dict):
            return reply.data
        code = reply.error.code.value if reply.error else ""
        raise _Refused(
            "refused" if code == "forbidden" else "no_tool" if code == "not_found" else "failed"
        )

    async def _cards(self, owner: UUID, device: UUID) -> DeviceLoad:
        """Clients before 0.2.2 cannot report their load, but they can run ``nvidia-smi``.

        The command is fixed. It needs a folder the owner allowed, only as a place to start in.
        """
        known = self._folders.pop(device, None)
        folders = [known] if known else []
        if not folders:
            info = await self._invoke(owner, device, "system.info", {})
            allowed = info.get("allowed")
            folders = (
                [x for x in allowed if isinstance(x, str)] if isinstance(allowed, list) else []
            )
        trouble: Trouble = "no_folder"
        for folder in folders[:3]:
            try:
                reply = await self._invoke(
                    owner,
                    device,
                    "shell.exec",
                    {"argv": [*_NVIDIA_SMI], "cwd": folder, "timeout_s": _TIMEOUT_S - 5},
                )
            except _Refused as error:  # The folder may be gone; another one may do.
                trouble = error.trouble
                continue
            if reply.get("timed_out"):
                raise _Refused("slow")
            cards = read_nvidia_smi(str(reply.get("stdout_tail") or ""))
            if reply.get("exit_code") != 0 or not cards:
                raise _Refused("failed")
            self._folders[device] = folder
            return DeviceLoad(gpus=cards)
        raise _Refused(trouble)

    async def _ask(self, owner: UUID, device: UUID, *, direct: bool) -> None:
        before = self._held.get(device)
        trouble: Trouble
        try:
            if direct:
                data = await self._invoke(owner, device, "system.status", {})
                load = DeviceLoad.model_validate(data)
            else:
                load = await self._cards(owner, device)
        except _Refused as error:
            trouble = error.trouble
        except TimeoutError:
            trouble = "slow"
        except DeviceUnavailable:
            trouble = "unreachable"
        except ValidationError:
            trouble = "failed"
        else:
            now = self._clock.now()
            self._held[device] = Reading(now, load, now)
            if before is None or before.trouble:
                _LOG.info("Device %s load: read, %d GPUs", device, len(load.gpus))
            return
        kept = before or Reading(self._clock.now())
        self._held[device] = replace(kept, asked=self._clock.now(), trouble=trouble)
        if before is None or before.trouble != trouble:
            _LOG.info("Device %s load: %s", device, trouble)

    def held(self, device: UUID) -> Reading | None:
        found = self._held.get(device)
        if found and found.taken and self._clock.now() - found.taken > _KEEP:
            return replace(found, load=None, taken=None)
        return found

    def pending(self, device: UUID) -> bool:
        return device in self._asking

    async def read(
        self,
        owner: UUID,
        device: UUID,
        *,
        direct: bool = True,
        now: bool = False,
        wait_s: float = 4,
    ) -> Reading | None:
        """The last reading, renewed when it is old or the reader asks for it.

        A slow device does not hold the page up: the answer arrives with the next read.
        """
        held = self._held.get(device)
        fresh = _AGAIN if now else _FRESH if direct else _CARDS_FRESH
        if held is None or self._clock.now() - held.asked >= fresh:
            task = self._asking.get(device)
            if task is None:
                task = self._asking[device] = asyncio.create_task(
                    self._ask(owner, device, direct=direct)
                )
                task.add_done_callback(lambda _: self._asking.pop(device, None))
            await asyncio.wait({task}, timeout=wait_s)
        return self.held(device)

    async def tick(self, find: Callable[[UUID, UUID], Awaitable[Device | None]]) -> None:
        """Keep a recent reading of every device that is online, whether or not a page is open."""
        now = self._clock.now()
        for owner, device, features in self._links.connected():
            held = self._held.get(device)
            if held is not None and now - held.asked < _EVERY:
                continue
            row = await find(owner, device)
            how = way(features, row) if row is not None else None
            if how is None:
                self._held[device] = Reading(now)
            else:
                await self.read(owner, device, direct=how == "status", wait_s=0)

    async def close(self) -> None:
        tasks = list(self._asking.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
