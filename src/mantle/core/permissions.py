"""Shared configuration and action vocabulary for M5-01."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

type ActionClass = Literal[
    "read",
    "record.write",
    "memory.write",
    "files.write",
    "device.exec",
    "job.launch",
    "job.move",
    "trigger.create",
    "agent.elevate",
    "external.send",
    "spend",
    "delete",
    "share.outside_project",
    "device.share",
]
type Verdict = Literal["allow", "ask", "deny"]
type Unit = Literal["usd", "gpu_hours"]
type Quantity = Annotated[FiniteFloat, Field(ge=0, strict=True)]
type Hour = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


class Limit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: Unit
    per: Literal["action", "day"]
    amount: Quantity


class PermissionRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action_class: ActionClass = Field(alias="class")
    scope: str | None = Field(default=None, min_length=1, max_length=1024)
    device: UUID | None = None
    limit: Limit | None = None
    decision: Verdict

    @model_validator(mode="after")
    def scope_boundary(self) -> Self:
        if self.scope is not None and (
            self.scope.strip() != self.scope
            or "\x00" in self.scope
            or any(part in ("", ".", "..") for part in self.scope.split("/"))
        ):
            raise ValueError("Invalid scope")
        return self


class AutopilotLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    gpu_hours_per_day: Quantity
    usd_per_day: Quantity
    allowed_devices: tuple[UUID, ...] = Field(max_length=100)
    quiet_hours: tuple[Hour, Hour]

    @model_validator(mode="after")
    def interval(self) -> Self:
        if self.quiet_hours[0] == self.quiet_hours[1]:
            raise ValueError("Quiet hours must have a distinct start and end")
        return self


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    preset: Literal["ask_every_time", "ask_for_risky", "autopilot_within_limits", "custom"]
    rules: tuple[PermissionRule, ...] = Field(default=(), max_length=100)
    limits: AutopilotLimits | None = None

    @model_validator(mode="after")
    def bounded_autopilot(self) -> Self:
        if (self.preset == "autopilot_within_limits") != (self.limits is not None):
            raise ValueError("Only autopilot uses the four required limits")
        return self
