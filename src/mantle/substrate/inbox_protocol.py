"""Private inbox records. Notification sources only contain identifiers."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, Protocol, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .jobs_protocol import Job
from .protocol import Owner, UnitOfWork

type Priority = Literal["low", "normal", "high", "urgent"]
type View = Literal["inbox", "unread", "later", "digest"]
type NoticeKind = Literal[
    "task.waiting",
    "task.failed",
    "task.done",
    "message.question",
    "approval.requested",
    "memory.question",
    "trigger.disabled",
    "workflow.notice",
    "research.notice",
    "connector.tools_changed",
    "learning.exam.due",
    "review.done",
    "review.redone",
    "review.redo_failed",
    "learning.plan.ready",
    "digest.ready",
]
type Change = Literal["read", "unread", "snooze", "resume"]
type Minute = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
type Cursor = tuple[datetime, UUID]
PRIORITIES: tuple[Priority, ...] = ("low", "normal", "high", "urgent")
DELIVER = "notification.deliver"


class MissingNotice(Exception):
    """Not visible to the current user."""


class StaleSettings(Exception):
    """Compare-and-swap failed."""


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class QuietHours(Model):
    enabled: bool = False
    start: Minute = "22:00"
    end: Minute = "08:00"
    time_zone: str = Field(
        default="UTC", min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_+/-]+$"
    )

    @model_validator(mode="after")
    def valid_zone(self) -> Self:
        if self.start == self.end:
            raise ValueError("Quiet hours need a distinct end")
        try:
            ZoneInfo(self.time_zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Invalid time zone") from None
        return self


class Channels(Model):
    in_app: bool = True
    minimum: Priority = "normal"


class Digest(Model):
    enabled: bool = True


class Preferences(Model):
    version: int = Field(ge=0, le=2147483647)
    quiet_hours: QuietHours = QuietHours()
    channels: Channels = Channels()
    digest: Digest = Digest()


class NoticeSource(Model):
    digest_id: UUID | None = None
    bot_id: UUID | None = None
    task_id: UUID | None = None
    conversation_id: UUID | None = None
    message_id: UUID | None = None
    approval_id: UUID | None = None
    question_id: UUID | None = None
    trigger_id: UUID | None = None
    workflow_step_id: UUID | None = None
    research_firing_id: UUID | None = None
    connector_change_id: UUID | None = None
    exam_plan_id: UUID | None = None
    review_id: UUID | None = None
    event_id: int | None = None


@dataclass(frozen=True, slots=True)
class WorkspaceNotifications:
    """Only the notification keys. An explicit empty channel set forbids all external sends."""

    channels: frozenset[str] | None = None
    quiet_hours: QuietHours | None = None

    @classmethod
    def parse(cls, values: JsonObject) -> Self:
        channels = None
        if "notify.channels" in values:
            raw = values["notify.channels"]
            channels = (
                frozenset(item for item in raw if isinstance(item, str))
                if isinstance(raw, list)
                else frozenset()
            )
        quiet = values.get("notify.quiet_hours")
        hours = None
        if isinstance(quiet, dict):
            hours = QuietHours.model_validate(
                {
                    "enabled": True,
                    "start": quiet.get("start"),
                    "end": quiet.get("end"),
                    "time_zone": quiet.get("tz"),
                }
            )
        return cls(channels, hours)


class Intent(Model):
    kind: NoticeKind
    priority: Priority
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(max_length=500)
    source: NoticeSource

    @property
    def key(self) -> str:
        target = (
            self.source.approval_id
            or self.source.question_id
            or self.source.message_id
            or self.source.task_id
            or self.source.trigger_id
            or self.source.workflow_step_id
            or self.source.research_firing_id
            or self.source.connector_change_id
            or self.source.exam_plan_id
            or self.source.review_id
            or self.source.digest_id
        )
        if target is None:
            raise ValueError("A notification requires a target")
        return f"{self.kind}:{target}"

    @property
    def destination(self) -> str:
        if self.source.question_id:
            return "/memory?view=review"
        if self.source.message_id and self.source.conversation_id:
            return f"/c/{self.source.conversation_id}?focus={self.source.message_id}"
        if self.source.task_id:
            return f"/tasks?focus={self.source.task_id}"
        return "/inbox"


class Delivery(Model):
    external: dict[str, str] = Field(default_factory=dict)
    in_app: bool
    digest: bool


class Notice(Intent):
    id: UUID
    link: str
    dedupe_key: str | None
    count: int = 1
    delivered: Delivery
    read_at: datetime | None = None
    snoozed_until: datetime | None = None
    created_at: datetime
    updated_at: datetime


class NoticeTask(Model):
    """What a task notice is about. Private text: never stored in the notice or sent outside."""

    notice_id: UUID
    title: str
    scope_id: str | None
    conversation_id: UUID | None
    conversation_title: str | None
    waiting_reason: str | None
    message_id: UUID | None = None
    text: str = ""
    """The start of the last finished message the bot wrote for the task."""


NOTICE_TEXT = 600


def merge(previous: Notice | None, item: Notice) -> Notice:
    if (
        previous
        and item.source.event_id is not None
        and previous.source.event_id is not None
        and item.source.event_id <= previous.source.event_id
    ):
        return previous
    if previous is None or item.created_at >= previous.created_at + timedelta(minutes=10):
        return item
    strongest = max((previous.priority, item.priority), key=PRIORITIES.index)
    return item.model_copy(
        update={
            "priority": strongest,
            "delivered": previous.delivered
            if previous.delivered.in_app
            and not item.delivered.in_app
            and item.snoozed_until is None
            else item.delivered,
            "id": previous.id,
            "count": previous.count + 1,
            "updated_at": max(previous.updated_at, item.updated_at),
            "created_at": previous.created_at,
            "snoozed_until": item.snoozed_until
            if strongest == "urgent" and previous.priority != "urgent"
            else max((v for v in (previous.snoozed_until, item.snoozed_until) if v), default=None),
        }
    )


def changed(ctx: TenantContext, reason: Literal["received", "updated", "settings"]) -> EventDraft:
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("system", None, "internal"),
        "notification.changed",
        {"user_id": str(ctx.user_id), "reason": reason},
    )


class InboxStore(Protocol):
    async def workspace_settings(
        self, ctx: TenantContext, source: NoticeSource
    ) -> WorkspaceNotifications: ...
    async def preferences(self, ctx: TenantContext) -> Preferences: ...
    async def save(
        self, ctx: TenantContext, data: Preferences, *, work: UnitOfWork | None = None
    ) -> Preferences: ...
    async def deliver(
        self, ctx: TenantContext, item: Notice, *, job: Job | None = None
    ) -> Notice | None: ...
    async def page(
        self,
        ctx: TenantContext,
        view: View,
        now: datetime,
        *,
        before: Cursor | None = None,
        limit: int = 50,
    ) -> tuple[list[Notice], int]: ...
    async def tasks(self, ctx: TenantContext, now: datetime) -> list[NoticeTask]:
        """The tasks behind the unread notices, newest first."""
        ...

    async def get(self, ctx: TenantContext, key: UUID) -> Notice: ...
    async def change(
        self,
        ctx: TenantContext,
        ids: list[UUID],
        action: Change,
        now: datetime,
        until: datetime | None = None,
        *,
        work: UnitOfWork | None = None,
    ) -> None: ...
    async def resolve(
        self,
        ctx: TenantContext,
        dedupe_key: str,
        now: datetime,
        *,
        through_event: int | None = None,
        job: Job | None = None,
    ) -> None: ...


def quiet_until(now: datetime, hours: QuietHours) -> datetime | None:
    if not hours.enabled:
        return None
    zone = ZoneInfo(hours.time_zone)
    local = now.astimezone(zone)
    start_hour, start_min = map(int, hours.start.split(":"))
    end_hour, end_min = map(int, hours.end.split(":"))
    # Compare actual instants. Wall times can disappear or occur twice.
    # Start on the first fold and use the later end, including a spring gap.
    for day in (local, local - timedelta(days=1)):
        start = day.replace(hour=start_hour, minute=start_min, second=0, microsecond=0, fold=0)
        end_day = day + timedelta(days=int(hours.start > hours.end))
        end = end_day.replace(hour=end_hour, minute=end_min, second=0, microsecond=0, fold=0)
        until = max(end.astimezone(UTC), end.replace(fold=1).astimezone(UTC))
        if start.astimezone(UTC) <= now.astimezone(UTC) < until:
            return until
    return None
