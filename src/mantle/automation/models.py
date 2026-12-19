"""Validated trigger definitions shared by the API and the worker."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from mantle.substrate.triggers_protocol import TriggerKind

from .conditions import compile_condition
from .schedule import calendar

type Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
type Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TriggerTemplate(Model):
    title: Title
    description: str = Field(default="", max_length=8000)
    priority: int = Field(default=0, strict=True, ge=-100, le=100)
    conversation_id: UUID | None = None
    """Post the task's answer in this chat (the bot must be a member); otherwise it stays in
    the task list."""

    @model_validator(mode="after")
    def printable(self) -> Self:
        if "\x00" in self.title + self.description:
            raise ValueError("Invalid task text")
        return self


class TriggerSpec(Model):
    cron: str | None = Field(default=None, max_length=128)
    timezone: str = Field(default="UTC", min_length=1, max_length=96)
    catch_up: Literal["none", "last", "all"] = "last"
    event_type: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.]{1,95}$")
    condition: str = Field(default="true", min_length=1, max_length=512)
    window_seconds: int | None = Field(default=None, ge=1, le=86400 * 31, strict=True)

    def validate_for(self, kind: TriggerKind) -> None:
        allowed: set[str] = set()
        if kind in ("schedule", "absence"):
            if not self.cron:
                raise ValueError("Missing schedule")
            calendar(self.cron, self.timezone)
            allowed.update(("cron", "timezone", "catch_up"))
        if kind in ("event", "absence"):
            if not self.event_type or self.event_type.startswith(("trigger.", "notification.")):
                raise ValueError("Invalid event type")
            compile_condition(self.condition)
            allowed.update(("event_type", "condition"))
        if kind == "absence":
            if not self.window_seconds:
                raise ValueError("Missing observation window")
            allowed.add("window_seconds")
        if self.model_fields_set - allowed:
            raise ValueError("Unexpected trigger options")

    def due(self, now: datetime) -> datetime | None:
        return calendar(self.cron, self.timezone).at(now) if self.cron else None


class TriggerDefinition(Model):
    bot_id: UUID
    name: Name
    kind: TriggerKind
    spec: TriggerSpec = Field(default_factory=TriggerSpec)
    task_template: TriggerTemplate
    enabled: StrictBool = True

    @model_validator(mode="after")
    def consistent(self) -> Self:
        self.spec.validate_for(self.kind)
        if "\x00" in self.name:
            raise ValueError("Invalid trigger name")
        return self


class TriggerChanges(Model):
    version: int = Field(ge=1, strict=True)
    name: Name | None = None
    task_template: TriggerTemplate | None = None
    spec: TriggerSpec | None = None
    enabled: StrictBool | None = None
