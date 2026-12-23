"""Daily inbox: captures that bots propose and routing rules that decide them (m34 §2.1, D-02).

A capture is a suggestion, never a write: bots submit one with ``daily.capture`` and nothing
reaches the to-do list, calendar, goals or memory until the user (or a rule the user allowed)
accepts it. Rows of other accounts are invisible and raise ``CaptureNotFound``.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type CaptureKind = Literal["todo", "event", "goal_progress", "memory", "row"]
type CaptureState = Literal["pending", "accepted", "edited", "dismissed", "expired"]
type CaptureTrust = Literal["internal", "untrusted"]
type SourceKind = Literal["conversation", "email", "file", "workspace", "routine"]
type RuleAction = Literal["suggest", "auto_accept", "ignore"]
type Decider = Literal["user", "rule"]

CAPTURE_KINDS: tuple[CaptureKind, ...] = ("todo", "event", "goal_progress", "memory", "row")
SOURCE_KINDS: tuple[SourceKind, ...] = ("conversation", "email", "file", "workspace", "routine")
RULE_ACTIONS: tuple[RuleAction, ...] = ("suggest", "auto_accept", "ignore")
AUTO_KINDS: frozenset[str] = frozenset({"todo", "row"})
"""Kinds a user-made ``auto_accept`` rule may take (m34 §2.1: events and memory always ask)."""
BUILTIN_RULES: tuple[str, ...] = ("explicit_note", "calendar_invite", "learning_result")
"""Built-in rules (0010 DS-4-4): they can be switched off but not deleted."""
CAPTURE_TTL_DAYS = 30
PENDING_LIMIT = 500


class CaptureNotFound(LookupError):
    """The capture or rule does not exist or belongs to someone else."""


class CaptureConflict(ValueError):
    def __init__(self, current: int, state: str = "") -> None:
        super().__init__("The capture changed since it was read")
        self.current = current
        self.state = state


class InvalidCapture(ValueError):
    """A field is out of range; the message names the field."""


@dataclass(frozen=True, slots=True)
class CaptureSource:
    kind: SourceKind = "conversation"
    ref: str | None = None
    """A conversation, message, file or run id; shown as the card's origin."""
    label: str | None = None
    """Short human label: 「和研究伙伴的对话」, 「邮件 · 导师」."""


@dataclass(frozen=True, slots=True)
class Capture:
    id: UUID
    kind: CaptureKind
    text: str
    proposal: JsonObject
    source: CaptureSource = field(default_factory=CaptureSource)
    quote: str | None = None
    bot_id: UUID | None = None
    trust: CaptureTrust = "internal"
    explicit: bool = False
    """The user asked for it in so many words (「记一下…」); only the bot's own run can say so."""
    state: CaptureState = "pending"
    result: JsonObject | None = None
    decided_by: Decider | None = None
    dedupe_key: str = ""
    expires_at: datetime | None = None
    decided_at: datetime | None = None
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RuleMatch:
    kind: CaptureKind | None = None
    bot_id: UUID | None = None
    source_kind: SourceKind | None = None

    def covers(self, capture: Capture) -> bool:
        return (
            (self.kind is None or self.kind == capture.kind)
            and (self.bot_id is None or self.bot_id == capture.bot_id)
            and (self.source_kind is None or self.source_kind == capture.source.kind)
        )


@dataclass(frozen=True, slots=True)
class RouteRule:
    id: UUID
    match: RuleMatch
    action: RuleAction
    target: JsonObject | None = None
    builtin: str | None = None
    enabled: bool = True
    hits: int = 0
    last_hit_at: datetime | None = None
    version: int = 1
    created_at: datetime | None = None


def check_text(name: str, value: str | None, limit: int, *, required: bool = True) -> None:
    text = (value or "").strip()
    if (required and not text) or len(text) > limit:
        raise InvalidCapture(name)


def check_capture(capture: Capture) -> None:
    if capture.kind not in CAPTURE_KINDS:
        raise InvalidCapture("kind")
    check_text("text", capture.text, 300)
    check_text("quote", capture.quote, 300, required=False)
    check_text("dedupe_key", capture.dedupe_key, 200)
    if capture.source.kind not in SOURCE_KINDS:
        raise InvalidCapture("source")
    check_text("source", capture.source.ref, 200, required=False)
    check_text("source", capture.source.label, 80, required=False)
    if capture.trust not in ("internal", "untrusted"):
        raise InvalidCapture("trust")


def check_rule(rule: RouteRule) -> None:
    if rule.action not in RULE_ACTIONS:
        raise InvalidCapture("action")
    if rule.match.kind is not None and rule.match.kind not in CAPTURE_KINDS:
        raise InvalidCapture("match")
    if rule.match.source_kind is not None and rule.match.source_kind not in SOURCE_KINDS:
        raise InvalidCapture("match")
    if rule.builtin is None and rule.action == "auto_accept" and rule.match.kind not in AUTO_KINDS:
        # Events and memory always need a person; a rule without a kind could auto-accept them.
        raise InvalidCapture("action")
    if rule.builtin is not None and rule.builtin not in BUILTIN_RULES:
        raise InvalidCapture("builtin")


class CaptureStore(Protocol):
    async def captures(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        states: tuple[CaptureState, ...] = ("pending",),
        kinds: tuple[CaptureKind, ...] = (),
        bot_id: UUID | None = None,
        limit: int = 200,
    ) -> list[Capture]:
        """Newest first. Pending captures past ``expires_at`` are reported as ``expired``."""
        ...

    async def get_capture(self, ctx: TenantContext, capture_id: UUID, now: datetime) -> Capture: ...

    async def add_capture(self, ctx: TenantContext, capture: Capture, now: datetime) -> Capture:
        """Store a new capture; a pending one with the same ``dedupe_key`` is returned instead."""
        ...

    async def decide(
        self,
        ctx: TenantContext,
        capture_id: UUID,
        state: CaptureState,
        now: datetime,
        *,
        expected: int,
        decided_by: Decider = "user",
        proposal: JsonObject | None = None,
        result: JsonObject | None = None,
    ) -> Capture:
        """Move a capture to ``state`` at the version the caller read (pending → decided, or a
        decided capture back to pending when its write failed or was undone)."""
        ...

    async def pending_count(self, ctx: TenantContext, now: datetime) -> int: ...

    async def rules(self, ctx: TenantContext) -> list[RouteRule]:
        """All rules; built-ins first."""
        ...

    async def save_rule(
        self, ctx: TenantContext, rule: RouteRule, now: datetime, *, expected: int | None = None
    ) -> RouteRule: ...

    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        """Built-in rules cannot be deleted (``InvalidCapture``)."""
        ...

    async def hit_rule(self, ctx: TenantContext, rule_id: UUID, now: datetime) -> None: ...
