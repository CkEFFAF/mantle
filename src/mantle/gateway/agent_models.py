"""The models and thinking levels each local agent offers, as the agent itself lists them.

Asking starts the agent on its device without sending a prompt. The list changes rarely, so the
last answer is kept and only renewed when it is old or a person asks for it.
"""

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.fabric.links import DeviceLinks, DeviceUnavailable

from .agent_quotas import QuotaTrouble, why

MODELS_FEATURE = "agent.models.v1"
_LOG = logging.getLogger(__name__)
_FRESH = timedelta(hours=6)
_AGAIN = timedelta(seconds=20)
_RETRY = timedelta(minutes=2)
_TIMEOUT_S = 60.0


class AgentOption(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(max_length=80)
    about: str = Field(default="", max_length=200)


class AgentModel(AgentOption):
    efforts: list[AgentOption] | None = Field(default=None, max_length=60)
    """Its thinking levels. Empty when it has none, null when the agent did not say."""


class _Report(BaseModel):
    model_config = ConfigDict(extra="ignore")
    supported: bool
    models: list[AgentModel] = Field(default_factory=list, max_length=60)
    current: str = Field(default="", max_length=120)
    effort: str = Field(default="", max_length=120)


@dataclass(frozen=True, slots=True)
class ModelReading:
    asked: datetime
    models: tuple[AgentModel, ...] = ()
    current: str = ""
    """What the agent uses when the bot does not choose."""
    effort: str = ""
    taken: datetime | None = None
    trouble: QuotaTrouble | None = None


type _Key = tuple[UUID, str]


class ModelReader:
    """Asks one agent at most once at a time, however many pages watch."""

    def __init__(self, links: DeviceLinks, clock: Clock, ids: IdSource) -> None:
        self._links, self._clock, self._ids = links, clock, ids
        self._held: dict[_Key, ModelReading] = {}
        self._asking: dict[_Key, asyncio.Task[None]] = {}

    async def _ask(self, owner: UUID, key: _Key, folder: str | None) -> None:
        device, agent = key
        args: JsonObject = {"agent": agent}
        if folder:
            args["cwd"] = folder
        trouble: QuotaTrouble = "failed"
        try:
            reply = await self._links.invoke(
                owner,
                device,
                "agent.models",
                args,
                run_id=self._ids(),
                timeout_s=_TIMEOUT_S,
            )
            if reply.ok:
                report, now = _Report.model_validate(reply.data), self._clock.now()
                self._held[key] = (
                    ModelReading(now, tuple(report.models), report.current, report.effort, now)
                    if report.supported and report.models
                    else ModelReading(now, trouble="unsupported")
                )
                return
            trouble = why(reply.error)
        except TimeoutError:
            trouble = "slow"
        except DeviceUnavailable:
            trouble = "unreachable"
        except ValidationError:
            pass
        now = self._clock.now()
        held = self._held.get(key) or ModelReading(now)
        self._held[key] = replace(held, asked=now, trouble=trouble)
        _LOG.info("Agent models on device %s: %s", device, trouble)

    def pending(self, device: UUID, agent: str) -> bool:
        return (device, agent) in self._asking

    async def read(
        self,
        owner: UUID,
        device: UUID,
        agent: str,
        *,
        now: bool = False,
        wait_s: float = 12,
        folder: str | None = None,
    ) -> ModelReading | None:
        key = (device, agent)
        held = self._held.get(key)
        wait = _AGAIN if now else _FRESH if held and held.trouble is None else _RETRY
        if held is None or self._clock.now() - held.asked >= wait:
            task = self._asking.get(key)
            if task is None:
                task = self._asking[key] = asyncio.create_task(self._ask(owner, key, folder))
                task.add_done_callback(lambda _: self._asking.pop(key, None))
            # A list that is only old is shown at once and renewed behind it.
            await asyncio.wait({task}, timeout=0 if held and held.models and not now else wait_s)
        return self._held.get(key)

    async def close(self) -> None:
        tasks = list(self._asking.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
