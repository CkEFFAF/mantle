"""How much of its plan each local agent has used, as the agent itself reports it.

Asking starts the agent on its device without sending a prompt, so it costs nothing but takes a
few seconds. It happens only when a page asks, and the last answer is kept.
"""

import asyncio
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from mantle_protocol import ErrorPayload
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.bots_protocol import Bot

type QuotaTrouble = Literal[
    "old_client", "unsupported", "slow", "failed", "unreachable", "login", "exited", "network"
]

QUOTA_FEATURE = "agent.quota.v1"
_LOG = logging.getLogger(__name__)
_FRESH = timedelta(minutes=5)
_AGAIN = timedelta(seconds=20)
_KEEP = timedelta(hours=12)
_TIMEOUT_S = 60.0
_DURATION = re.compile(r"P(?:(\d{1,3})W)?(?:(\d{1,3})D)?(?:T(?:(\d{1,4})H)?(?:(\d{1,5})M)?)?")

_REASONS: tuple[tuple[QuotaTrouble, re.Pattern[str]], ...] = (
    (
        "login",
        re.compile(r"authenticat|unauthori[sz]ed|\b401\b|log(?:ged)? ?in|sign(?:ed)? ?in", re.I),
    ),
    ("exited", re.compile(r"^The agent (?:exited|is not installed)", re.I)),
    (
        "network",
        re.compile(
            r"network|error sending request|fetch|connect|ENOTFOUND|ETIMEDOUT|\bDNS\b|\b403\b", re.I
        ),
    ),
)


def why(error: ErrorPayload | None) -> QuotaTrouble:
    """What the person can do about it. The agent's own words are neither kept nor logged."""
    words = error.message if error else ""
    return next((name for name, pattern in _REASONS if pattern.search(words)), "failed")


class QuotaWindow(BaseModel):
    """One limit of a plan. ``minutes`` is its length: 300 is five hours, 10080 a week."""

    pool: str
    label: str
    minutes: int | None
    used_percent: float
    resets_at: datetime | None


class _Meter(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str = Field(default="", max_length=80)
    window: str = Field(default="", max_length=80)
    used_percent: float | None = Field(default=None, alias="usedPercent", ge=0, le=1000)
    resets_at: AwareDatetime | None = Field(default=None, alias="resetsAt")


class _Pool(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str = Field(default="", max_length=80)
    meters: list[_Meter] = Field(default_factory=list, max_length=16)


class _Report(BaseModel):
    model_config = ConfigDict(extra="ignore")
    supported: bool
    pools: list[_Pool] = Field(default_factory=list, max_length=16)


def minutes(duration: str) -> int | None:
    """``PT5H`` is 300. Months and years have no fixed length."""
    found = _DURATION.fullmatch(duration)
    if found is None:
        return None
    weeks, days, hours, mins = (int(x or 0) for x in found.groups())
    return ((weeks * 7 + days) * 24 + hours) * 60 + mins or None


def windows(report: _Report) -> tuple[QuotaWindow, ...]:
    return tuple(
        QuotaWindow(
            pool=pool.label,
            label=meter.label,
            minutes=minutes(meter.window),
            used_percent=min(100.0, round(meter.used_percent, 1)),
            resets_at=meter.resets_at,
        )
        for pool in report.pools
        for meter in pool.meters
        if meter.used_percent is not None
    )


@dataclass(frozen=True, slots=True)
class QuotaReading:
    asked: datetime
    windows: tuple[QuotaWindow, ...] = ()
    taken: datetime | None = None
    trouble: QuotaTrouble | None = None


type _Key = tuple[UUID, str]


def usual_folder(bots: Iterable[Bot], device: UUID, agent: str) -> str | None:
    """Where a bot of the owner runs this agent. A command may start only from there."""
    for bot in bots:
        runs = bot.runtime
        if runs.get("device_id") == str(device) and runs.get("agent") == agent:
            folder = runs.get("cwd")
            return folder if isinstance(folder, str) and folder else None
    return None


class QuotaReader:
    """Asks one agent at most once at a time, however many pages watch."""

    def __init__(self, links: DeviceLinks, clock: Clock, ids: IdSource) -> None:
        self._links, self._clock, self._ids = links, clock, ids
        self._held: dict[_Key, QuotaReading] = {}
        self._asking: dict[_Key, asyncio.Task[None]] = {}

    async def _ask(self, owner: UUID, key: _Key, folder: str | None) -> None:
        device, agent = key
        args: JsonObject = {"agent": agent}
        if folder:
            args["cwd"] = folder
        trouble: QuotaTrouble
        try:
            reply = await self._links.invoke(
                owner,
                device,
                "agent.quota",
                args,
                run_id=self._ids(),
                timeout_s=_TIMEOUT_S,
            )
            if reply.ok:
                report = _Report.model_validate(reply.data)
                now = self._clock.now()
                if report.supported:
                    self._held[key] = QuotaReading(now, windows(report), now)
                else:
                    self._held[key] = QuotaReading(now, trouble="unsupported")
                return
            trouble = why(reply.error)
        except TimeoutError:
            trouble = "slow"
        except DeviceUnavailable:
            trouble = "unreachable"
        except ValidationError:
            trouble = "failed"
        now = self._clock.now()
        self._held[key] = replace(
            self._held.get(key) or QuotaReading(now), asked=now, trouble=trouble
        )
        _LOG.info("Agent quota on device %s: %s", device, trouble)

    def held(self, device: UUID, agent: str) -> QuotaReading | None:
        found = self._held.get((device, agent))
        if found and found.taken and self._clock.now() - found.taken > _KEEP:
            return replace(found, windows=(), taken=None)
        return found

    def pending(self, device: UUID, agent: str) -> bool:
        return (device, agent) in self._asking

    async def read(
        self,
        owner: UUID,
        device: UUID,
        agent: str,
        *,
        now: bool = False,
        wait_s: float = 4,
        folder: str | None = None,
    ) -> QuotaReading | None:
        """The last reading, renewed when it is old. A slow agent does not hold the page up."""
        key = (device, agent)
        held = self._held.get(key)
        if held is None or self._clock.now() - held.asked >= (_AGAIN if now else _FRESH):
            task = self._asking.get(key)
            if task is None:
                task = self._asking[key] = asyncio.create_task(self._ask(owner, key, folder))
                task.add_done_callback(lambda _: self._asking.pop(key, None))
            await asyncio.wait({task}, timeout=wait_s)
        return self.held(device, agent)

    async def close(self) -> None:
        tasks = list(self._asking.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
