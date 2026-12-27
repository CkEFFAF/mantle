"""Why bots woke up in a chat, for the one-line markers in the client (0015 §5)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from mantle.substrate.background_protocol import BACKGROUND_SOURCE
from mantle.substrate.research_automation_protocol import AUTOMATION_SOURCE
from mantle.substrate.tasks_protocol import (
    HANDOFF_REPLY_SOURCE,
    HANDOFF_SOURCE,
    Task,
    TaskStatus,
    WaitingOn,
)

type ActivityKind = Literal[
    "schedule", "event", "reminder", "automation", "handoff", "handoff_reply"
]
_SOURCES: dict[str, ActivityKind] = {
    "research.reminder": "reminder",
    "research.run.report": "event",
    BACKGROUND_SOURCE: "event",
    AUTOMATION_SOURCE: "automation",
    HANDOFF_SOURCE: "handoff",
    HANDOFF_REPLY_SOURCE: "handoff_reply",
}
_TRIGGERS: dict[str, ActivityKind] = {
    "schedule": "schedule",
    "event": "event",
    "absence": "event",
    "webhook": "event",
}
DETAIL_CHARS = 4000


@dataclass(frozen=True, slots=True)
class Activity:
    task_id: UUID
    kind: ActivityKind
    bot_id: UUID
    from_bot_id: UUID | None
    message_id: UUID | None
    """The message the system wrote in the user's name to start the task, if any."""
    title: str
    detail: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    created_at: datetime
    updated_at: datetime


def _id(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def activity_of(task: Task, triggers: Mapping[UUID, tuple[str, str]]) -> Activity | None:
    """``None`` for work the user asked for. ``triggers`` maps an id to its kind and name."""
    source = str(task.created_by.get("source") or "")
    title = task.title
    if task.trigger_id is not None:
        # A deleted trigger still explains itself as an automation.
        trigger, name = triggers.get(task.trigger_id, ("", ""))
        kind = _TRIGGERS.get(trigger, "automation")
        title = name or title
    elif task.workflow_run_id is not None:
        kind = "automation"
    elif source in _SOURCES:
        kind = _SOURCES[source]
    else:
        return None
    return Activity(
        task.id,
        kind,
        task.bot_id,
        _id(task.created_by.get("id")) if kind in ("handoff", "handoff_reply") else None,
        _id(task.created_by.get("message_id")),
        title,
        task.description[:DETAIL_CHARS],
        task.status,
        task.waiting_on,
        task.created_at,
        task.updated_at,
    )
