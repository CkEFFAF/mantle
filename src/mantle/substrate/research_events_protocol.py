"""Experiment events and project error classes (m32 §2.7, §4.15; R-15).

Events come from the SDK, the device supervisor or the server. Each has a globally unique id
(retries are ignored); exit-like events of the same run, kind and fingerprint merge into one.
Payloads are structured and short; log text is untrusted data and never a prompt.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type EventSource = Literal["sdk", "supervisor", "server"]
type ClassField = Literal["exc_type", "message", "stderr"]
EVENT_KINDS = (
    "exp.run.started",
    "exp.run.stage",
    "exp.run.check",
    "exp.run.error",
    "exp.run.nonfinite",
    "exp.run.stalled",
    "exp.run.stopped",
    "exp.run.finished",
    "exp.run.custom",
    "exp.run.best",
    "exp.run.plateau",
    "exp.run.evaluated",
    "exp.run.checkpoint",
    "exp.run.artifact",
    "exp.run.phase",
    "exp.run.resumed",
    "exp.run.note",
    "exp.run.alert",
    "exp.run.attention",
    "exp.queue.dispatched",
    "exp.queue.failed_to_start",
    "exp.queue.held",
    "exp.gpu.freed",
    "exp.gpu.busy",
    "exp.device.offline",
)
MERGED_KINDS = frozenset(
    {"exp.run.error", "exp.run.stopped", "exp.run.finished", "exp.run.stalled"}
)
ERROR_CLASSES = (
    "oom",
    "nccl",
    "cuda_driver",
    "disk_full",
    "file_not_found",
    "data_error",
    "nonfinite",
    "killed",
    "user_code",
    "unknown",
)
FINGERPRINT = re.compile(r"[0-9a-f]{12}")
MAX_PAYLOAD = 16 * 1024


class EventNotFound(LookupError):
    pass


class InvalidEvent(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class Event:
    id: UUID
    scope_id: str
    kind: str
    source: EventSource
    run_id: UUID | None = None
    queue_item_id: UUID | None = None
    device_id: UUID | None = None
    seq: int = 0
    err_class: str | None = None
    fingerprint: str | None = None
    payload: JsonObject = field(default_factory=dict)
    stderr_ref: UUID | None = None
    sources: tuple[str, ...] = ()
    """Every source that reported this event (after merging)."""
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ClassRule:
    id: UUID
    scope_id: str
    err_class: str
    pattern: str
    field: ClassField
    version: int = 1


def check_event(event: Event) -> None:
    if event.kind not in EVENT_KINDS:
        raise InvalidEvent("kind")
    if event.source not in ("sdk", "supervisor", "server"):
        raise InvalidEvent("source")
    if event.err_class is not None and event.err_class not in ERROR_CLASSES:
        raise InvalidEvent("err_class")
    if event.fingerprint is not None and FINGERPRINT.fullmatch(event.fingerprint) is None:
        raise InvalidEvent("fingerprint")
    if not 0 <= event.seq < 2**31:
        raise InvalidEvent("seq")
    if len(json.dumps(event.payload)) > MAX_PAYLOAD:
        raise InvalidEvent("payload")
    if len(event.scope_id) > 1024:
        raise InvalidEvent("scope_id")


def check_rule(rule: ClassRule) -> None:
    if rule.err_class not in ERROR_CLASSES or rule.field not in ("exc_type", "message", "stderr"):
        raise InvalidEvent("class")
    if not 0 < len(rule.pattern) <= 300:
        raise InvalidEvent("pattern")
    try:
        re.compile(rule.pattern)
    except re.error:
        raise InvalidEvent("pattern") from None


class EventStore(Protocol):
    async def add(self, ctx: TenantContext, event: Event, now: datetime) -> tuple[Event, bool]:
        """Store an event; returns (stored, created). A known id or a merge returns created=False."""
        ...

    async def events(
        self,
        ctx: TenantContext,
        *,
        run_id: UUID | None = None,
        scope_id: str | None = None,
        kind: str | None = None,
        limit: int = 200,
        timeline: bool = False,
    ) -> list[Event]:
        """Newest first, or per run by seq. Mixed-producer timelines use occurrence time."""
        ...

    async def by_fingerprint(
        self, ctx: TenantContext, scope_id: str, fingerprint: str
    ) -> list[Event]:
        """Earlier error events with this fingerprint, newest first (at most 50)."""
        ...

    async def purge(self, ctx: TenantContext, before: datetime) -> int: ...

    async def rules(self, ctx: TenantContext, scope_id: str) -> list[ClassRule]: ...

    async def save_rule(self, ctx: TenantContext, rule: ClassRule, now: datetime) -> ClassRule: ...

    async def delete_rule(self, ctx: TenantContext, rule_id: UUID) -> None: ...
