"""Inputs and outputs of Mantle's three-block context compiler."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.trust import RefId, TrustLevel
from mantle.substrate.context_protocol import ContextBlock as ContextBlock
from mantle.substrate.context_protocol import ContextKind as ContextKind
from mantle.substrate.context_protocol import ContextPiece as ContextPiece
from mantle.substrate.context_protocol import ContextTraceItem
from mantle.substrate.context_protocol import Tier as Tier
from mantle.substrate.wake_protocol import WakePacket

type Role = Literal["system", "user", "assistant"]
IncludedItem = ContextTraceItem


class ContextBudgetExceeded(ValueError):
    """The stable instructions and final user message exceed the model budget."""


@dataclass(frozen=True, slots=True)
class KnowledgeBoundary:
    user_id: UUID
    bot_scope: str
    projects: tuple[str, ...]
    task_scope: str | None = None
    # Applies only to automatic memory retrieval. Explicit requests and
    # conversation access keep using the full knowledge boundary.
    memory_roots: tuple[str, ...] | None = None
    shared_memory_root: str | None = None

    def memory_proximity(self, scope: str) -> float:
        if scope == self.shared_memory_root:
            return 0.7
        return self.proximity(scope)

    def allows_default_memory(self, scope: str) -> bool:
        if scope == self.shared_memory_root:
            return True
        return bool(self.proximity(scope)) and (
            self.memory_roots is None
            or scope == f"user:{self.user_id}"
            or any(scope == root or scope.startswith(root + "/") for root in self.memory_roots)
        )

    def proximity(self, scope: str) -> float:
        if scope == f"user:{self.user_id}":
            return 0.7
        if scope == self.bot_scope or scope.startswith(self.bot_scope + "/"):
            proximity = 0.8
        elif any(scope == project or scope.startswith(project + "/") for project in self.projects):
            proximity = 0.9
        else:
            return 0.0
        if self.task_scope is not None and (
            scope == self.task_scope or scope.startswith(self.task_scope + "/")
        ):
            return 1.0
        return proximity

    def roots(self) -> tuple[str, ...]:
        return (self.bot_scope, *self.projects)


@dataclass(frozen=True, slots=True)
class CompileRequest:
    boundary: KnowledgeBoundary
    now: datetime
    instructions: str
    query: str
    window_tokens: int
    output_tokens: int
    query_trust: TrustLevel = "trusted"
    query_source: RefId = "message:current"
    # What the task carries beyond the message: a passage, a record digest, the steps to follow.
    brief: str = ""
    tool_tokens: int = 0
    blocks: frozenset[ContextBlock] = frozenset(("stable", "recalled", "conversation"))
    exclude_ids: frozenset[UUID] = frozenset()
    profile: tuple[ContextPiece, ...] = ()
    pins: tuple[ContextPiece, ...] = ()
    # Research project manual and state for project bots (m32 §4.14), kept in the stable block.
    onboarding: tuple[ContextPiece, ...] = ()
    candidates: tuple[ContextPiece, ...] = ()
    earlier: tuple[ContextPiece, ...] = ()
    recent: tuple[ContextPiece, ...] = ()
    wake: WakePacket | None = None
    sensitive_pending: bool = False


@dataclass(frozen=True, slots=True)
class CompiledMessage:
    role: Role
    text: str


@dataclass(frozen=True, slots=True)
class CompiledContext:
    messages: tuple[CompiledMessage, ...]
    included: tuple[IncludedItem, ...]
    prefix_hash: str
    tokens: int
    tainted_by: tuple[RefId, ...]


class ContextPort(Protocol):
    def compile(self, request: CompileRequest) -> CompiledContext: ...
