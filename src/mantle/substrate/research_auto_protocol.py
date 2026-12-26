"""Automatic handling rules, firings and stop requests (m32 §2.7, §4.15.5; R-17).

Rules are data: a trigger (event kind plus equality conditions) and a list of deterministic
actions. They run on the server when an event arrives; no model call, no free-form expressions.
Each firing has a dedupe key: ``(rule, run, kind, fingerprint)`` for what a run has once, the event
for what may happen many times in it; cooldowns and daily limits apply.
Stopping a run is a request the user approves (unless the rule says otherwise); the queue worker
on the device delivers it.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

ACTIONS = (
    "notify",
    "requeue",
    "hold_queue",
    "release_queue",
    "dispatch_next",
    "move_item",
    "stop_run",
    "mark_outcome",
    "draft_finding",
    "propose_baseline",
    "request_test_eval",
    "escalate_to_bot",
)
CONDITIONS = frozenset(
    {
        *("err_class", "result", "seen", "source", "status", "end_reason", "notable"),
        # What a script says with the SDK (0023 §5).
        *("name", "stage", "rule", "metric", "level", "checkpoint", "artifact", "ok"),
    }
)
type FiringOutcome = Literal[
    "done", "skipped_cooldown", "skipped_limit", "needs_approval", "failed", "dry_run"
]
type StopState = Literal["requested", "approved", "rejected", "delivered"]


class AutoNotFound(LookupError):
    pass


class AutoConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("version_conflict")
        self.current = current


class InvalidAuto(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class AutoRule:
    id: UUID
    scope_id: str
    name: str
    trigger: JsonObject
    actions: tuple[JsonObject, ...]
    template: str | None = None
    cooldown_s: int = 0
    max_per_day: int = 50
    enabled: bool = True
    version: int = 1


@dataclass(frozen=True, slots=True)
class Firing:
    id: UUID
    rule_id: UUID
    event_id: UUID
    dedupe_key: str
    outcome: FiringOutcome
    actions: tuple[JsonObject, ...] = ()
    run_id: UUID | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AutoNotice:
    scope_id: str
    firing_id: UUID
    rule_id: UUID
    at: datetime
    run_id: UUID | None
    baseline: bool


def notice_baseline(firing: Firing) -> bool | None:
    """None means no notice. A skipped candidate is not a baseline proposal."""
    if firing.outcome not in ("done", "needs_approval"):
        return None
    baseline = None
    for action in firing.actions:
        if action.get("ok") is not True or "skipped" in action:
            continue
        if action.get("do") == "propose_baseline":
            return True
        if action.get("do") == "notify":
            baseline = False
    return baseline


@dataclass(frozen=True, slots=True)
class StopRequest:
    id: UUID
    scope_id: str
    run_id: UUID | None
    queue_item_id: UUID | None
    reason: str
    requested_by: JsonObject = field(default_factory=dict)
    state: StopState = "requested"
    device_id: UUID | None = None
    version: int = 1
    created_at: datetime | None = None


def check_rule(rule: AutoRule) -> None:
    if not rule.name.strip() or len(rule.name) > 80:
        raise InvalidAuto("name")
    kind = rule.trigger.get("kind")
    if not isinstance(kind, str) or not kind.startswith("exp."):
        raise InvalidAuto("trigger")
    where = rule.trigger.get("where", {})
    if not isinstance(where, dict) or len(where) > 8:
        raise InvalidAuto("trigger")
    for key, value in where.items():
        if key not in CONDITIONS:
            raise InvalidAuto("trigger")
        if not isinstance(value, str | bool | list) or (
            isinstance(value, list) and len(value) > 12
        ):
            raise InvalidAuto("trigger")
    if not 1 <= len(rule.actions) <= 8:
        raise InvalidAuto("actions")
    for action in rule.actions:
        if action.get("do") not in ACTIONS:
            raise InvalidAuto("actions")
        fallback = action.get("else", [])
        if not isinstance(fallback, list) or any(
            not isinstance(a, dict) or a.get("do") not in ACTIONS or "else" in a for a in fallback
        ):
            raise InvalidAuto("actions")
    if not 0 <= rule.cooldown_s <= 7 * 86400 or not 1 <= rule.max_per_day <= 1000:
        raise InvalidAuto("limits")


def reservation(firing: Firing) -> bool:
    return firing.outcome == "failed" and firing.actions == ({"interrupted": True},)


class AutoStore(Protocol):
    async def rules(self, ctx: TenantContext, scope_id: str) -> list[AutoRule]: ...

    async def save_rule(
        self, ctx: TenantContext, rule: AutoRule, now: datetime, *, expected: int | None = None
    ) -> AutoRule: ...

    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None: ...

    async def record(self, ctx: TenantContext, firing: Firing, now: datetime) -> Firing | None:
        """Store a firing; None when the dedupe key was already used."""
        ...

    async def finish_firing(self, ctx: TenantContext, result: Firing) -> Firing:
        """Finalize only a reserved firing. A missing or already finalized id is not writable."""
        ...

    async def firings(
        self,
        ctx: TenantContext,
        *,
        rule_id: UUID | None = None,
        run_id: UUID | None = None,
        since: datetime | None = None,
        limit: int = 200,
    ) -> list[Firing]: ...

    async def notices(
        self, ctx: TenantContext, *, scope_id: str | None, since: datetime, limit: int = 1000
    ) -> list[AutoNotice]:
        """One safe notice per firing, restricted to active projects before the limit."""
        ...

    async def request_stop(
        self, ctx: TenantContext, stop: StopRequest, now: datetime
    ) -> StopRequest: ...

    async def stops(
        self,
        ctx: TenantContext,
        *,
        scope_id: str | None = None,
        states: tuple[str, ...] = ("requested", "approved"),
    ) -> list[StopRequest]: ...

    async def set_stop(
        self, ctx: TenantContext, stop_id: UUID, state: StopState, expected: int
    ) -> StopRequest: ...
