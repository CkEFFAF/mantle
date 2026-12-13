"""Single-device placement. A gateway process can never be a candidate."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from mantle.core.protocol import JsonObject
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.device_access_protocol import InvalidPath, normal_path
from mantle.substrate.devices_protocol import CapabilityAd

type Migration = Literal["stateless", "checkpointable", "data_bound", "device_bound"]
type Op = Literal["shell.exec", "compute.job"]
type Text = Annotated[str, StringConstraints(min_length=1, max_length=2048)]
type Argv = Annotated[tuple[Text, ...], Field(min_length=1, max_length=64)]
type Image = Annotated[
    str, StringConstraints(max_length=255, pattern=r"^[a-z0-9][a-z0-9./:_-]*@sha256:[a-f0-9]{64}$")
]


class DeviceJob(BaseModel):
    """An immutable, owner-submitted plan. Each step is a complete argv, never shell text."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    op: Op
    cwd: Text
    steps: tuple[Argv, ...] = Field(min_length=1, max_length=32, repr=False)
    device_id: UUID | None = None
    data_devices: tuple[UUID, ...] = Field(default=(), max_length=32)
    environment: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.-]{1,60}$")] | None = None
    container: Literal["docker", "podman"] | None = None
    image: Image | None = None
    gpu: Literal["nvidia", "amd"] | None = None
    vram_gb: int = Field(default=0, ge=0, le=4096, strict=True)
    timeout_s: int = Field(default=600, ge=1, le=86400, strict=True)
    deadline: AwareDatetime | None = None
    return_home: StrictBool = False

    @model_validator(mode="after")
    def coherent(self) -> Self:
        try:
            normal_path(self.cwd)
        except InvalidPath as err:
            raise ValueError("Invalid job working folder") from err
        if not (
            self.cwd.startswith("/") or self.cwd[1:3] in (":/", ":\\") and self.cwd[:1].isalpha()
        ):
            raise ValueError("Jobs require an absolute working folder")
        if any(not step[0].strip() or any("\x00" in arg for arg in step) for step in self.steps):
            raise ValueError("Invalid step arguments")
        if len(self.model_dump_json().encode()) > 49152:
            raise ValueError("Job is too large")
        if len(set(self.data_devices)) != len(self.data_devices):
            raise ValueError("Use distinct data locations")
        if self.device_id and self.data_devices and self.device_id not in self.data_devices:
            raise ValueError("The fixed device does not hold the data")
        if self.op == "shell.exec" and (
            self.device_id is None or self.container or self.gpu or self.vram_gb
        ):
            raise ValueError("Shell tasks require a fixed device and the host environment")
        if bool(self.image) != bool(self.container):
            raise ValueError("Specify a container engine and an immutable image together")
        if self.container and (self.gpu or self.vram_gb):
            raise ValueError("Container GPU access is not enabled")
        if self.checkpointed and not (self.image or self.environment or self.device_id):
            raise ValueError("Movable steps require a matching environment or image")
        if self.return_home and (not self.checkpointed or self.device_id):
            raise ValueError("Automatic return requires a movable check point")
        return self

    @property
    def checkpointed(self) -> bool:
        return len(self.steps) > 1

    @property
    def migration(self) -> Migration:
        if self.device_id:
            return "device_bound"
        if self.data_devices:
            return "data_bound"
        return "checkpointable" if self.checkpointed else "stateless"

    def eligible_ids(self, bot: Bot) -> tuple[UUID, ...]:
        return tuple(
            dict.fromkeys(k for k in (bot.home_device, *bot.allowed_devices) if k is not None)
        )

    def targets(self, bot: Bot) -> tuple[UUID, ...]:
        if self.device_id:
            return (self.device_id,)
        return self.eligible_ids(bot)

    def arguments(self, step: int) -> JsonObject:
        return {
            "cwd": self.cwd,
            "argv": list(self.steps[step]),
            "timeout_s": self.timeout_s,
            **({"job_step": True} if self.op == "shell.exec" else {}),
            **({"container": self.container, "image": self.image} if self.container else {}),
        }


@dataclass(frozen=True, slots=True)
class Candidate:
    id: UUID
    owner_id: UUID
    online: bool
    features: frozenset[str]
    ads: tuple[CapabilityAd, ...]
    labels: tuple[str, ...] = ()
    remote: bool = False
    hops: int = 0
    bandwidth_mbps: float = 0

    def accepts(self, job: DeviceJob) -> bool:
        if not self.online or "invoke.v1" not in self.features:
            return False
        if job.op == "shell.exec" and "shell" not in self.features:
            return False
        if job.op == "compute.job" and "jobs.v1" not in self.features:
            return False
        if job.environment and f"env:{job.environment}" not in self.labels:
            return False
        if job.data_devices and self.id not in job.data_devices:
            return False
        for ad in self.ads:
            if (
                ad.capability != job.op
                or ad.version < 1
                or ad.health == "unavailable"
                or ad.policy.get("mode") not in ("allow", "ask")
            ):
                continue
            engines = ad.attributes.get("containers")
            if job.container and (not isinstance(engines, list) or job.container not in engines):
                continue
            if job.gpu or job.vram_gb:
                gpus = ad.attributes.get("gpus")
                if not isinstance(gpus, list) or not any(
                    isinstance(gpu, dict)
                    and (not job.gpu or str(gpu.get("vendor", "")).lower() == job.gpu)
                    and (
                        not job.vram_gb
                        or (
                            isinstance((mem := gpu.get("vram_gb")), (float, int))
                            and not isinstance(mem, bool)
                            and mem >= job.vram_gb
                        )
                    )
                    for gpu in gpus
                ):
                    continue
            return True
        return False


@dataclass(frozen=True, slots=True)
class Choice:
    device_id: UUID | None
    reason: Literal[
        "fixed", "current", "home", "allowed", "resident", "offline", "deadline", "forbidden"
    ]
    remote: bool = False


def choose(
    owner_id: UUID,
    bot: Bot,
    job: DeviceJob,
    devices: tuple[Candidate, ...],
    now: datetime,
    *,
    previous: UUID | None = None,
    at_checkpoint: bool = False,
) -> Choice:
    """Explicit targets are hard constraints. Listed resident devices are the last tier."""
    if job.deadline and job.deadline <= now:
        return Choice(None, "deadline")
    if bot.status != "active":
        return Choice(None, "forbidden")
    order = job.eligible_ids(bot)
    allowed = set(order)
    if job.device_id and not order:
        allowed.add(job.device_id)
    if job.device_id and job.device_id not in allowed:
        return Choice(None, "forbidden")
    if not allowed or (job.data_devices and allowed.isdisjoint(job.data_devices)):
        return Choice(None, "forbidden")
    valid = {
        d.id: d for d in devices if d.owner_id == owner_id and d.id in allowed and d.accepts(job)
    }
    if job.device_id:
        return Choice(job.device_id, "fixed") if job.device_id in valid else Choice(None, "offline")
    if previous in valid and not (job.return_home and at_checkpoint and bot.home_device in valid):
        return Choice(previous, "current")
    if bot.home_device in valid:
        return Choice(bot.home_device, "home")
    for key in order:
        if key in valid and "always-on" not in valid[key].labels:
            return Choice(key, "allowed")
    if valid:
        rank = {key: i for i, key in enumerate(order)}
        resident = min(
            valid.values(), key=lambda item: (item.hops, -item.bandwidth_mbps, rank[item.id])
        )
        return Choice(resident.id, "resident")
    return Choice(None, "offline")
