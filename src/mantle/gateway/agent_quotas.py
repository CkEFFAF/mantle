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
from typing import Any, Literal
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
_LAUNCH_WAIT_S = 8.0
_NEARLY = 80.0
_PLANS = frozenset({"plan", "codex"})
"""The pool every turn of Claude Code or Codex draws on. Others limit one model only."""
_PAID = frozenset({"extra_usage", "credits"})
"""What the agent goes on with, by itself, once the plan is used up."""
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
    status: str = Field(default="", max_length=80)
    used_percent: float | None = Field(default=None, alias="usedPercent", ge=0, le=1000)
    resets_at: AwareDatetime | None = Field(default=None, alias="resetsAt")


class _Pool(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default="", max_length=80)
    state: str = Field(default="", max_length=20)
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
class UsedUp:
    """The agent said its plan is used up. ``until`` is absent when it gave no reset time."""

    until: datetime | None = None


def used_up(report: _Report) -> UsedUp | None:
    """Only the agent's own clear word counts, never a percentage: an unknown pool, a limit of
    one model, or credits the agent can still spend all leave it able to work."""
    plan = next((p for p in report.pools if p.id in _PLANS), None)
    if plan is None or any(p.id in _PAID and p.state == "available" for p in report.pools):
        return None
    full = [m for m in plan.meters if m.status == "exceeded"]
    if plan.state != "exhausted" and (plan.state or not full):
        return None
    resets = [m.resets_at for m in full if m.resets_at is not None]
    return UsedUp(max(resets) if resets and len(resets) == len(full) else None)


@dataclass(frozen=True, slots=True)
class QuotaReading:
    asked: datetime
    windows: tuple[QuotaWindow, ...] = ()
    taken: datetime | None = None
    trouble: QuotaTrouble | None = None
    used_up: UsedUp | None = None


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
                    self._held[key] = QuotaReading(
                        now, windows(report), now, used_up=used_up(report)
                    )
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
            return replace(found, windows=(), taken=None, used_up=None)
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

    async def spent(self, owner: UUID, device: UUID, agent: str, folder: str) -> bool:
        """Whether the agent has just said that its plan is used up, asked before a launch.
        No answer in time, or an unclear one, is a no: the agent is then started as usual."""
        held = self.held(device, agent)
        near = held is not None and (
            held.used_up is not None or any(w.used_percent >= _NEARLY for w in held.windows)
        )
        found = await self.read(
            owner, device, agent, now=near, wait_s=_LAUNCH_WAIT_S, folder=folder
        )
        now = self._clock.now()
        return (
            found is not None
            and found.trouble is None
            and found.used_up is not None
            and found.taken is not None
            and now - found.taken < _FRESH
            and (found.used_up.until is None or found.used_up.until > now)
        )

    async def close(self) -> None:
        tasks = list(self._asking.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def quota_reader(state: Any, links: DeviceLinks) -> QuotaReader:
    """The one reader of this server, so pages and launches share an answer."""
    reader: QuotaReader | None = getattr(state, "agent_quotas", None)
    if reader is None:
        reader = state.agent_quotas = QuotaReader(links, state.device_clock, state.device_ids)
    return reader


async def plan_used_up(
    state: Any, links: DeviceLinks, owner: UUID, device: UUID, agent: str, folder: str
) -> bool:
    features = links.online(owner, device)
    if features is None or QUOTA_FEATURE not in features:
        return False
    return await quota_reader(state, links).spent(owner, device, agent, folder)
