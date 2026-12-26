"""Memory items, embeddings and recall scoring shared by every memory store."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.sensitivity import classify
from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource, TrustLevel, content_trust, derive, recorded_origin

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type MemoryKind = Literal[
    "fact", "preference", "decision", "procedure", "result", "todo", "profile", "knowledge"
]
type MemoryStatus = Literal["active", "superseded", "expired", "archived", "deleted"]
type MemoryTier = Literal["confirmed", "observed", "tentative"]
type Trust = TrustLevel
type Signal = Literal["useful", "wrong", "stale", "archive", "restore"]

MEMORY_KINDS: tuple[MemoryKind, ...] = (
    "fact",
    "preference",
    "decision",
    "procedure",
    "result",
    "todo",
    "profile",
    "knowledge",
)
MAX_CONTENT = 4000
MAX_SUMMARY = 200
IMPORTANT = 0.9
"""What a chat taught that changes later work. The default is 0.5."""
MAX_RECALL_TEXT = 2000
CANDIDATES = 50
EMBED_MEMORY = "memory.embed"
RECENCY_HALF_LIFE_DAYS = 30.0
RRF_K = 60
WEIGHTS = {"relevance": 0.45, "recency": 0.20, "importance": 0.15, "scope": 0.10, "feedback": 0.10}
_TOKEN = re.compile(r"\w+", re.UNICODE)


class MemoryNotFound(LookupError):
    """The memory does not exist or is not visible to the caller."""


class MemoryForbidden(PermissionError):
    """The caller can see the memory or scope but may not change it."""


class MemoryConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("Memory version conflict")
        self.current = current


class InvalidMemory(ValueError):
    """Content, scope, embedding or query limits were not met."""


type Sensitivity = Literal["normal", "personal", "sensitive"]


@dataclass(frozen=True, slots=True)
class Readers:
    mode: Literal["all_bots", "bots", "none"]
    bot_ids: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        if self.mode not in ("all_bots", "bots", "none"):
            raise InvalidMemory
        if (self.mode == "bots") != bool(self.bot_ids) or len(set(self.bot_ids)) != len(
            self.bot_ids
        ):
            raise InvalidMemory
        if any(not isinstance(b, UUID) or not b.int for b in self.bot_ids):
            raise InvalidMemory

    def allows(self, bot_id: UUID) -> bool:
        if not bot_id.int:
            return False
        return self.mode == "all_bots" or (self.mode == "bots" and bot_id in self.bot_ids)

    def as_json(self) -> JsonObject:
        result: JsonObject = {"mode": self.mode}
        if self.bot_ids:
            result["bot_ids"] = [str(bot_id) for bot_id in self.bot_ids]
        return result


@dataclass(frozen=True, slots=True)
class MemoryItem:
    id: UUID
    owner: Owner
    scope_id: str
    kind: MemoryKind
    content: str
    summary: str | None
    importance: float
    confidence: float
    trust: Trust
    provenance: JsonObject
    status: MemoryStatus
    superseded_by: UUID | None
    authority_bot_id: UUID | None
    valid_until: datetime | None
    last_used_at: datetime | None
    use_count: int
    feedback: int
    version: int
    created_at: datetime
    updated_at: datetime
    tier: MemoryTier = "observed"
    episode_id: UUID | None = None
    statement_at: datetime | None = None
    sensitivity: Sensitivity = "normal"
    readers: Readers | None = None

    def visible_tier(self, reader: UUID) -> MemoryTier:
        if content_trust(self.trust, self.provenance, reader=reader) == "untrusted":
            return "tentative"
        return self.tier


@dataclass(frozen=True, slots=True)
class MemoryDraft:
    id: UUID
    scope_id: str
    kind: MemoryKind
    content: str
    summary: str | None = None
    importance: float = 0.5
    confidence: float = 1.0
    trust: Trust = "internal"
    provenance: JsonObject = field(default_factory=dict)
    authority_bot_id: UUID | None = None
    valid_until: datetime | None = None
    tier: MemoryTier | None = None
    episode_id: UUID | None = None
    statement_at: datetime | None = None
    sensitivity: Sensitivity | None = None
    readers: Readers | None = None

    def classification(self) -> Sensitivity:
        return self.sensitivity or classify(self.content, self.summary)

    def tier_for(self, reader: UUID) -> MemoryTier:
        return self.tier or _source_tier(self.trust, self.provenance, reader)


@dataclass(frozen=True, slots=True)
class MemoryChanges:
    content: str | None = None
    summary: str | None = None
    kind: MemoryKind | None = None
    importance: float | None = None
    valid_until: datetime | None = None
    source: ContentSource | None = None
    sensitivity: Sensitivity | None = None
    readers: Readers | None = None
    reset_readers: bool = False

    def apply(self, item: MemoryItem, reader: UUID, now: datetime) -> MemoryItem:
        if item.kind == "knowledge":
            if self != MemoryChanges(readers=Readers("none"), source=self.source):
                raise MemoryForbidden
            return replace(item, readers=self.readers)
        if self.reset_readers and self.readers is not None:
            raise InvalidMemory
        trust, provenance = self.content_source(item, reader)
        content = self.content if self.content is not None else item.content
        summary = self.summary_for(item, reader)
        sensitivity = item.sensitivity
        if self.sensitivity is not None:
            sensitivity = self.sensitivity
        elif (content, summary) != (item.content, item.summary) and classify(
            content, summary
        ) == "sensitive":
            sensitivity = "sensitive"
        changed = replace(
            item,
            trust=trust,
            provenance=provenance,
            tier=self.tier_for(item, reader),
            statement_at=item.statement_at if self.content is None else now,
            content=content,
            summary=summary,
            sensitivity=sensitivity,
            readers=None if self.reset_readers else self.readers or item.readers,
            kind=item.kind if self.kind is None else self.kind,
            importance=item.importance if self.importance is None else self.importance,
            valid_until=item.valid_until if self.valid_until is None else self.valid_until,
        )
        validate_draft(
            MemoryDraft(
                changed.id,
                changed.scope_id,
                changed.kind,
                changed.content,
                changed.summary,
                changed.importance,
                sensitivity=sensitivity,
            )
        )
        return changed

    def content_source(self, item: MemoryItem, reader: UUID) -> ContentSource:
        if self.source is None or (self.content is None and self.summary is None):
            return item.trust, item.provenance
        trust, provenance = self.source
        if self.content is not None and _source_tier(trust, provenance, reader) == "confirmed":
            return trust, provenance
        current = content_trust(item.trust, item.provenance, reader=reader)
        return derive((trust, current)), provenance

    def tier_for(self, item: MemoryItem, reader: UUID) -> MemoryTier:
        if self.source is None or (self.content is None and self.summary is None):
            return item.tier
        tier = _source_tier(*self.source, reader)
        return item.tier if tier == "confirmed" and self.content is None else tier

    def summary_for(self, item: MemoryItem, reader: UUID) -> str | None:
        if self.summary is not None:
            return self.summary
        if (
            self.source is not None
            and self.content is not None
            and self.tier_for(item, reader) == "confirmed"
        ):
            return None
        return item.summary


def _source_tier(trust: Trust, provenance: JsonObject, reader: UUID) -> MemoryTier:
    level = content_trust(trust, provenance, reader=reader)
    if level == "untrusted":
        return "tentative"
    if level == "trusted" and provenance.get("kind") == "user":
        return "confirmed"
    return "observed"


def apply_signal(current: "MemoryItem", signal: Signal, now: datetime) -> "MemoryItem":
    """What the owner's verdict does to a memory. Archived ones are kept but never recalled."""
    if current.kind == "knowledge":
        raise MemoryForbidden
    match signal:
        case "useful":
            return replace(current, feedback=current.feedback + 1)
        case "wrong":
            return replace(current, feedback=current.feedback - 1, status="archived")
        case "stale":
            return replace(current, valid_until=now)
        case "archive" if current.status == "active":
            return replace(current, status="archived")
        case "restore" if current.status == "archived":
            # A fresh statement date keeps the nightly pass from archiving it again.
            return replace(current, status="active", statement_at=now)
        case _:
            raise MemoryConflict(current.version)


def tombstone(item: MemoryItem) -> MemoryItem:
    return replace(
        item,
        content="[deleted]",
        summary=None,
        status="deleted",
        provenance={},
        episode_id=None,
        superseded_by=None,
        valid_until=None,
        statement_at=None,
    )


@dataclass(frozen=True, slots=True)
class Embedding:
    model: str
    vector: tuple[float, ...]

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,128}", self.model):
            raise InvalidMemory
        if not 1 <= len(self.vector) <= 4096 or not all(math.isfinite(v) for v in self.vector):
            raise InvalidMemory

    def literal(self) -> str:
        return "[" + ",".join(repr(float(v)) for v in self.vector) + "]"


@dataclass(frozen=True, slots=True)
class RecallQuery:
    scopes: tuple[str, ...]
    text: str
    kinds: tuple[MemoryKind, ...] = ()
    descendants: bool = True
    embedding: Embedding | None = None
    limit: int = 10
    touch: bool = True
    vector_first: bool = False
    bot_id: UUID | None = None
    run_id: UUID | None = None

    def __post_init__(self) -> None:
        if not 1 <= len(self.scopes) <= 16 or not 1 <= self.limit <= 50:
            raise InvalidMemory
        if not self.text.strip() or len(self.text) > MAX_RECALL_TEXT:
            raise InvalidMemory


@dataclass(frozen=True, slots=True)
class ScoredMemory:
    item: MemoryItem
    score: float
    parts: dict[str, float]


def validate_draft(draft: MemoryDraft) -> None:
    if not 1 <= len(draft.content) <= MAX_CONTENT or not draft.content.strip():
        raise InvalidMemory
    if draft.summary is not None and len(draft.summary) > MAX_SUMMARY:
        raise InvalidMemory
    if not (0 <= draft.importance <= 1 and 0 <= draft.confidence <= 1):
        raise InvalidMemory
    if draft.sensitivity not in (None, "normal", "personal", "sensitive"):
        raise InvalidMemory
    if draft.kind == "knowledge" or draft.kind not in MEMORY_KINDS:
        raise InvalidMemory


_CJK = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def tokens(text: str) -> set[str]:
    """Words of ``text``, with every CJK character as its own word (see migration 0023)."""
    return {token.casefold() for token in _TOKEN.findall(_CJK.sub(r" \g<0> ", text))}


def in_scopes(scope_id: str, scopes: Sequence[str], descendants: bool) -> int | None:
    """The index of the first requested scope that holds ``scope_id``, if any."""
    for index, scope in enumerate(scopes):
        if scope_id == scope or (descendants and scope_id.startswith(scope + "/")):
            return index
    return None


def score(
    items: Sequence[MemoryItem],
    text_ranks: dict[UUID, int],
    vector_ranks: dict[UUID, int],
    query: RecallQuery,
    now: datetime,
) -> list[ScoredMemory]:
    """Combine reciprocal-rank relevance with recency, importance, scope and feedback."""
    scored = []
    for item in items:
        fused = sum(
            1 / (RRF_K + rank)
            for rank in (text_ranks.get(item.id), vector_ranks.get(item.id))
            if rank
        )
        relevance = fused * RRF_K / 2  # Ranked first in both lists scores about 1.
        age_days = max((now - (item.last_used_at or item.updated_at)).total_seconds(), 0) / 86400
        recency = 0.5 ** (age_days / RECENCY_HALF_LIFE_DAYS)
        position = in_scopes(item.scope_id, query.scopes, query.descendants)
        proximity = 1.0 if position is None else 1.0 / (1 + position)
        feedback = 1 / (1 + math.exp(-item.feedback))
        parts = {
            "relevance": relevance,
            "recency": recency,
            "importance": item.importance,
            "scope": proximity,
            "feedback": feedback,
        }
        total = sum(WEIGHTS[name] * value for name, value in parts.items())
        scored.append(ScoredMemory(item, round(total, 6), parts))
    preferred_ranks = vector_ranks if query.vector_first else {}
    scored.sort(
        key=lambda entry: (
            preferred_ranks.get(entry.item.id, CANDIDATES + 1),
            -entry.score,
            entry.item.id,
        )
    )
    return scored[: query.limit]


def memory_event(
    ctx: TenantContext, item: MemoryItem, event_type: str, **fields: str
) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        item.owner,
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {"user_id": str(ctx.user_id), "memory_id": str(item.id), "kind": item.kind, **fields},
        scope_id=item.scope_id,
        request_id=UUID(request_id) if request_id else None,
        trust=content_trust(item.trust, item.provenance, reader=ctx.user_id),
        provenance=recorded_origin(item.provenance, f"memory:{item.id}"),
    )


@dataclass(frozen=True, slots=True)
class MemoryBrowse:
    # Classify already-stale records consistently while the maintenance job is pending.
    at: datetime | None = None
    text: str = ""
    status: MemoryStatus = "active"
    kind: MemoryKind | None = None
    tier: MemoryTier | None = None
    scope: str | None = None
    since: datetime | None = None
    before: tuple[datetime, UUID] | None = None
    limit: int = 50
    roots: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= 101 or len(self.text) > 200 or "\x00" in self.text:
            raise InvalidMemory


class MemoryStore(Protocol):
    async def waiting_embeddings(self, ctx: TenantContext, model: str, at: datetime) -> int:
        """Count active personal memories eligible for nightly indexing without this model."""

    async def active_count(self, ctx: TenantContext, scope_id: str, at: datetime) -> int:
        """Count an owner's active memories at the exact scope, without reading content."""

    async def browse(
        self, ctx: TenantContext, filters: MemoryBrowse, *, bot_id: UUID | None = None
    ) -> list[MemoryItem]:
        """Browser view across the user's own scopes, excluding group and global records."""

    async def remember(
        self,
        ctx: TenantContext,
        draft: MemoryDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem: ...

    async def get(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        *,
        include_deleted: bool = False,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> MemoryItem | None:
        """Read a visible memory, with optional access to its tombstone."""

    async def list_items(
        self,
        ctx: TenantContext,
        scope_id: str,
        *,
        kinds: tuple[MemoryKind, ...] = (),
        status: MemoryStatus = "active",
        tier: MemoryTier | None = None,
        text: str = "",
        before: tuple[datetime, UUID] | None = None,
        limit: int = 50,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> list[MemoryItem]: ...

    async def update(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        changes: MemoryChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem: ...

    async def retract(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        expected_version: int | None = None,
    ) -> MemoryItem: ...

    async def feedback(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        signal: Signal,
        now: datetime,
        *,
        expected_version: int | None = None,
    ) -> MemoryItem: ...

    async def store_embedding(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        embedding: Embedding,
        now: datetime,
        *,
        expected_content: str | None = None,
    ) -> None: ...

    async def recall(
        self, ctx: TenantContext, query: RecallQuery, now: datetime
    ) -> list[ScoredMemory]: ...

    async def search(
        self,
        ctx: TenantContext,
        text: str,
        *,
        limit: int = 20,
        at: datetime | None = None,
        bot_id: UUID | None = None,
    ) -> list[MemoryItem]:
        """Best matches first, excluding expired items before limiting when given ``at``."""
        ...
