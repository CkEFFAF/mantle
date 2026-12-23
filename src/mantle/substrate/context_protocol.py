"""Tenant-scoped inputs for context retrieval."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, TrustLevel

from .memory_protocol import Embedding, MemoryKind, MemoryTier

SENSITIVE_NOTICE = "有一条敏感记忆可能相关（需要批准）"

type ContextKind = MemoryKind | Literal["episode", "pin", "plugin", "message"]
type Tier = MemoryTier
type ContextBlock = Literal["stable", "recalled", "conversation"]


@dataclass(frozen=True, slots=True)
class ContextPiece:
    id: UUID
    scope_id: str
    kind: ContextKind
    text: str
    source: RefId
    trust: TrustLevel
    at: datetime
    tier: Tier = "observed"
    role: Literal["user", "assistant"] = "user"
    valid_until: datetime | None = None
    text_rank: int | None = None
    vector_rank: int | None = None
    similarity: float | None = None
    external_sources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ContextSearch:
    roots: tuple[str, ...]
    text: str
    now: datetime
    embedding: Embedding | None = None
    include_personal: bool = True
    include_archived: bool = False
    kinds: tuple[ContextKind, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    automatic: bool = False
    bot_id: UUID | None = None
    run_id: UUID | None = None
    exact_memory_scope: str | None = None


@dataclass(frozen=True, slots=True)
class RecallSelection:
    pieces: tuple[ContextPiece, ...]
    include_archived: bool
    explicit_scope: bool = False
    bot_id: UUID | None = None
    run_id: UUID | None = None
    sensitive_pending: bool = False


@dataclass(frozen=True, slots=True)
class ContextTraceItem:
    id: UUID
    kind: ContextKind
    block: ContextBlock
    tokens: int
    score: float | None = None


@dataclass(frozen=True, slots=True)
class ContextTrace:
    run_id: UUID
    blocks: tuple[ContextTraceItem, ...]
    prefix_hash: str
    tokens: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryUse:
    run_id: UUID
    block: ContextBlock
    tokens: int
    score: float | None
    created_at: datetime


class ContextSource(Protocol):
    async def candidates(
        self, ctx: TenantContext, search: ContextSearch
    ) -> tuple[ContextPiece, ...]: ...

    async def sensitive(
        self,
        ctx: TenantContext,
        search: ContextSearch,
        pins: tuple[UUID, ...] = (),
        *,
        profiles: bool = False,
    ) -> tuple[tuple[UUID, str], ...]: ...

    async def earlier(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        before: datetime,
        *,
        task_id: UUID | None = None,
        also_tasks: tuple[UUID, ...] = (),
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> tuple[ContextPiece, ...]: ...

    async def visible_pieces(
        self,
        ctx: TenantContext,
        memories: tuple[UUID, ...],
        episodes: tuple[UUID, ...],
        now: datetime,
        *,
        include_archived: bool,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
        exact_memory_scope: str | None = None,
    ) -> tuple[ContextPiece, ...]: ...
