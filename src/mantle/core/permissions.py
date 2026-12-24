"""Shared configuration and action vocabulary for M5-01."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

type ActionClass = Literal[
    "read",
    "web.read",
    "record.write",
    "memory.write",
    "files.write",
    "device.exec",
    "device.admin",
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


class ResearchAction(StrEnum):
    """m32 §5.1 policy names, distinct from the callable tool names."""

    ARCHIVE_WRITE = "research.archive.write"
    FINDING_WRITE = "research.finding.write"
    QUEUE_SUBMIT = "research.queue.submit"
    QUEUE_REORDER = "research.queue.reorder"
    RUN_STOP = "research.run.stop"
    BASELINE_WRITE = "research.baseline.write"
    TEST_EVAL_REQUEST = "research.test_eval.request"
    DOC_EDIT = "research.doc.edit"
    STOP_RULE_WRITE = "research.stop_rule.write"


RESEARCH_ACTIONS: Mapping[str, ActionClass] = MappingProxyType(
    {
        ResearchAction.ARCHIVE_WRITE: "record.write",
        ResearchAction.FINDING_WRITE: "record.write",
        ResearchAction.QUEUE_SUBMIT: "job.launch",
        ResearchAction.QUEUE_REORDER: "job.move",
        ResearchAction.RUN_STOP: "job.move",
        ResearchAction.BASELINE_WRITE: "record.write",
        ResearchAction.TEST_EVAL_REQUEST: "job.launch",
        ResearchAction.DOC_EDIT: "files.write",
        ResearchAction.STOP_RULE_WRITE: "record.write",
    }
)
LOCKED_ACTIONS: frozenset[str] = frozenset(
    {ResearchAction.TEST_EVAL_REQUEST, ResearchAction.STOP_RULE_WRITE}
)


class Limit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: Unit
    per: Literal["action", "day"]
    amount: Quantity


class PermissionRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action_class: ActionClass = Field(alias="class")
    action: ResearchAction | None = None
    scope: str | None = Field(default=None, min_length=1, max_length=1024)
    device: UUID | None = None
    limit: Limit | None = None
    decision: Verdict

    @model_validator(mode="after")
    def validate_rule(self) -> Self:
        if self.action is not None:
            if self.action in LOCKED_ACTIONS and self.decision == "allow":
                raise PydanticCustomError("locked_action", "This action requires confirmation")
            if RESEARCH_ACTIONS[self.action] != self.action_class:
                raise ValueError("Action class does not match action")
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

    preset: Literal[
        "ask_every_time", "ask_for_risky", "autopilot_within_limits", "full_trust", "custom"
    ]
    rules: tuple[PermissionRule, ...] = Field(default=(), max_length=100)
    limits: AutopilotLimits | None = None

    @model_validator(mode="after")
    def bounded_autopilot(self) -> Self:
        if (self.preset == "autopilot_within_limits") != (self.limits is not None):
            raise ValueError("Only autopilot uses the four required limits")
        return self
