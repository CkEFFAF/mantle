"""Memory items, embeddings and recall scoring shared by every memory store."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource, TrustLevel, content_trust, derive, recorded_origin

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type MemoryKind = Literal[
    "fact", "preference", "decision", "procedure", "result", "todo", "profile"
]
type MemoryStatus = Literal["active", "superseded", "archived", "deleted"]
type Trust = TrustLevel
type Signal = Literal["useful", "wrong", "stale"]

MEMORY_KINDS: tuple[MemoryKind, ...] = (
    "fact",
    "preference",
    "decision",
    "procedure",
    "result",
    "todo",
    "profile",
)
MAX_CONTENT = 4000
MAX_SUMMARY = 200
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


@dataclass(frozen=True, slots=True)
class MemoryChanges:
    content: str | None = None
    summary: str | None = None
    kind: MemoryKind | None = None
    importance: float | None = None
    valid_until: datetime | None = None
    source: ContentSource | None = None

    def content_source(self, item: MemoryItem, reader: UUID) -> ContentSource:
        if self.source is None or (self.content is None and self.summary is None):
            return item.trust, item.provenance
        trust, provenance = self.source
        current = content_trust(item.trust, item.provenance, reader=reader)
        return derive((trust, current)), provenance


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

    def __post_init__(self) -> None:
        if not 1 <= len(self.scopes) <= 16 or not 1 <= self.limit <= 50:
            raise InvalidMemory
        if not self.text.strip() or len(self.text) > 2000:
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
    if draft.kind not in MEMORY_KINDS:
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
    scored.sort(key=lambda entry: (-entry.score, entry.item.id))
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


class MemoryStore(Protocol):
    async def remember(
        self,
        ctx: TenantContext,
        draft: MemoryDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem: ...

    async def get(self, ctx: TenantContext, memory_id: UUID) -> MemoryItem | None: ...

    async def list_items(
        self,
        ctx: TenantContext,
        scope_id: str,
        *,
        kinds: tuple[MemoryKind, ...] = (),
        status: MemoryStatus = "active",
        before: tuple[datetime, UUID] | None = None,
        limit: int = 50,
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
        self, ctx: TenantContext, memory_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> MemoryItem: ...

    async def feedback(
        self, ctx: TenantContext, memory_id: UUID, signal: Signal, now: datetime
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

    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[MemoryItem]:
        """Every visible active memory matching ``text``, best match first."""
        ...
