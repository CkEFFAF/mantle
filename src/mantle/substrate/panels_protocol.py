"""Private panel preferences and bounded read models (m21)."""

from datetime import datetime
from hashlib import sha256
from typing import Literal, Protocol, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .tasks_protocol import TaskStatus, WaitingOn
from .triggers_protocol import Outcome, TriggerKind

PanelKind = Literal[
    "tasks", "questions", "triggers", "records", "files", "usage", "devices", "custom"
]
RecordKind = Literal["note", "todo", "bookmark", "decision", "item"]
KINDS: tuple[PanelKind, ...] = get_args(PanelKind)


class PanelModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PanelConfig(PanelModel):
    visible: StrictBool = True
    record_type: RecordKind | None = None


class Panel(PanelModel):
    panel: PanelKind
    config: PanelConfig


class PanelLayout(PanelModel):
    panels: tuple[Panel, ...] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def valid_layout(self) -> "PanelLayout":
        if {item.panel for item in self.panels} != set(KINDS):
            raise ValueError("Each panel must appear exactly once")
        if not any(item.config.visible for item in self.panels):
            raise ValueError("Keep at least one visible panel")
        for item in self.panels:
            if item.config.record_type and item.panel not in ("custom", "records"):
                raise ValueError("Only record panels support record types")
            if item.panel == "custom" and not item.config.record_type:
                raise ValueError("A custom panel needs a registered record type")
        return self

    @property
    def revision(self) -> str:
        # Layout-only edits must not invalidate active approvals or agent sessions.
        return sha256(self.model_dump_json().encode()).hexdigest()

    def active(self, kind: PanelKind) -> bool:
        return any(p.panel == kind and p.config.visible for p in self.panels)

    @classmethod
    def stored(cls, value: list[object]) -> "PanelLayout":
        if value and isinstance(value[0], dict):
            return cls.model_validate({"panels": value})
        # Old templates contain strings like notes, drafts or sources. Resolve
        # the built-in views without rewriting preferences on first load.
        names: list[PanelKind] = ["tasks", "questions", "triggers"]
        aliases: dict[str, PanelKind] = {
            "notes": "records",
            "sources": "records",
            "drafts": "records",
            "experiments": "records",
            "calendar": "records",
        }
        for raw in value:
            if not isinstance(raw, str):
                continue
            name = aliases.get(raw, raw)
            for kind in KINDS:
                if name == kind and kind not in names:
                    names.append(kind)
        return cls(
            panels=tuple(
                Panel(
                    panel=kind,
                    config=PanelConfig(
                        visible=kind in names, record_type="todo" if kind == "custom" else None
                    ),
                )
                for kind in dict.fromkeys([*names, *KINDS])
            )
        )


class PanelUpdate(PanelLayout):
    revision_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class PanelTask(PanelModel):
    id: UUID
    bot_id: UUID
    conversation_id: UUID | None
    title: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    waiting_reason: str | None
    progress: JsonObject
    version: int
    device: str | None
    model: str | None


class PanelTrigger(PanelModel):
    id: UUID
    name: str
    kind: TriggerKind
    enabled: bool
    next_fire_at: datetime | None
    last_fired_at: datetime | None
    last_result: Outcome | None
    version: int


class PanelChoice(PanelModel):
    id: str
    label: str


class PanelQuestion(PanelModel):
    id: UUID
    conversation_id: UUID
    prompt: str
    options: tuple[PanelChoice, ...]


class PanelApproval(PanelModel):
    id: UUID
    op: str
    task_id: UUID | None


class PanelItem(PanelModel):
    scope_id: str
    id: UUID
    kind: str
    title: str
    updated_at: datetime


class PanelDevice(PanelModel):
    id: UUID
    name: str
    online: bool


class PanelLimit(PanelModel):
    period: str
    amount: str
    unit: str


class PanelUsage(PanelModel):
    requests: int
    tokens: int
    limits: tuple[PanelLimit, ...]


class Sidebar(PanelModel):
    bot_id: UUID
    layout: PanelLayout
    revision_id: str
    tasks: tuple[PanelTask, ...] = ()
    triggers: tuple[PanelTrigger, ...] = ()
    questions: tuple[PanelQuestion, ...] = ()
    approvals: tuple[PanelApproval, ...] = ()
    records: tuple[PanelItem, ...] = ()
    custom: tuple[PanelItem, ...] = ()
    files: tuple[PanelItem, ...] = ()
    devices: tuple[PanelDevice, ...] = ()
    usage: PanelUsage | None = None


class StaleLayout(ValueError):
    pass


class PanelStore(Protocol):
    async def read(
        self, ctx: TenantContext, bot_id: UUID, now: datetime, *, files: bool
    ) -> Sidebar: ...
    async def configure(
        self, ctx: TenantContext, bot_id: UUID, change: PanelUpdate
    ) -> PanelLayout: ...
