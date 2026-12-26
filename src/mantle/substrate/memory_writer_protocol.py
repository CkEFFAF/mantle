"""Contracts for structured memory proposals and an atomic writer commit."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel

from .episodes_protocol import Episode, EpisodeEvidence
from .jobs_protocol import Job, JobDraft
from .memory_protocol import MAX_CONTENT, MemoryKind, MemoryStatus, MemoryTier

WRITE_MEMORY = "memory.write"
_REMEMBER = re.compile(
    r"^\s*(?:(?:请|帮我)?记住|(?:please\s+)?remember\b)|[，,。.]\s*请记住[。.!！\s]*$", re.I
)
type WriteAction = Literal["add", "reinforce", "update", "supersede", "expire"]
type LineageOperation = (
    WriteAction
    | Literal["promote", "demote", "archive", "edit", "forget", "undo"]
    | Literal["share", "propose", "approve", "reject"]
)
type SuggestedScope = Literal["task", "project", "bot", "personal"]
type MemoryAnswer = Literal["use_new", "keep_old", "keep_both"]
type AnswerResult = Literal["accepted", "not_found", "conflict"]
type UndoTarget = Literal["change", "episode", "import"]


class ProposedWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    action: WriteAction
    target_id: UUID | None = None
    text: str | None = Field(default=None, min_length=1, max_length=MAX_CONTENT)
    kind: MemoryKind
    scope: SuggestedScope | None = None
    evidence_ids: tuple[UUID, ...] = Field(min_length=1, max_length=32)
    quoted_id: UUID | None = None
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    valid_until: AwareDatetime | None = None
    importance: int | None = Field(default=None, ge=1, le=3)
    """1 passes with the day, 2 is worth looking up, 3 changes later work (0016 §8)."""

    @model_validator(mode="after")
    def check_action(self) -> Self:
        if self.kind == "knowledge":
            raise ValueError("Only learning can create knowledge memories")
        writes_text = self.action in ("add", "update", "supersede")
        if (self.target_id is None) != (self.action == "add"):
            raise ValueError("Only operations on an existing memory require a target")
        if writes_text != (self.text is not None) or (
            self.text is not None and (not self.text.strip() or "\x00" in self.text)
        ):
            raise ValueError("Only operations that write content require text")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Evidence references must be unique")
        if self.quoted_id is not None and self.quoted_id not in self.evidence_ids:
            raise ValueError("The quotation must be among the citations")
        return self


@dataclass(frozen=True, slots=True)
class WriteDecision:
    proposal: ProposedWrite
    scope_id: str
    kind: MemoryKind
    tier: MemoryTier
    trust: TrustLevel
    disposition: Literal["commit", "ask"]
    target_version: int | None = None


@dataclass(frozen=True, slots=True)
class WriterCommit:
    job: Job
    episode: Episode
    evidence: tuple[EpisodeEvidence, ...]
    decisions: tuple[WriteDecision, ...]


@dataclass(frozen=True, slots=True)
class MemoryQuestion:
    id: UUID
    existing_memory_id: UUID
    episode_id: UUID | None
    reason: str
    existing_text: str
    proposed_text: str | None
    action: WriteAction
    message_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LineageEntry:
    id: UUID
    memory_id: UUID
    operation: LineageOperation
    before: JsonObject | None
    after: JsonObject
    actor: JsonObject
    episode_id: UUID | None
    evidence: list[JsonObject]
    undone_by: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class WrittenMemory:
    """A memory change that came out of a chat, without its text (0016 §5)."""

    id: UUID
    """The lineage entry, which is what gets undone."""
    memory_id: UUID
    operation: LineageOperation
    source: str
    bot_id: UUID | None
    """The bot whose private memory it is."""
    by_bot_id: UUID | None
    """The bot that wrote it itself. Unset for background extraction."""
    personal: bool
    kind: MemoryKind
    tier: MemoryTier
    importance: float
    status: MemoryStatus
    undone: bool
    created_at: datetime


def writable_scopes(episode: Episode, evidence: Sequence[EpisodeEvidence]) -> frozenset[str]:
    """The episode's own scope, and the private memory of each bot that took part in it."""
    return frozenset(
        (episode.scope_id, *(row.bot_scope for row in evidence if row.bot_scope is not None))
    )


def asks_to_keep(row: EpisodeEvidence) -> bool:
    """The user said to remember it."""
    return row.role == "user" and row.trust == "trusted" and bool(_REMEMBER.search(row.text))


def eligible_for_writing(evidence: Sequence[EpisodeEvidence]) -> bool:
    user_turns = [row for row in evidence if row.role == "user" and row.message_id is not None]
    return len(user_turns) >= 3 or any(asks_to_keep(row) for row in user_turns)


def memory_write_job(episode: Episode, now: datetime) -> JobDraft:
    return JobDraft(
        "background",
        WRITE_MEMORY,
        now,
        f"memory.write:{episode.id}",
        episode.owner.id,
        {"episode_id": str(episode.id)},
    )


class MemoryWriterStore(Protocol):
    async def read_elsewhere(self, ctx: TenantContext, episode: Episode) -> frozenset[UUID]:
        """Messages of this episode that already taught something through another one."""

    async def finish(self, ctx: TenantContext, batch: WriterCommit, now: datetime) -> bool:
        """Complete the job and commit eligible effects in the same transaction."""

    async def postpone(
        self, ctx: TenantContext, job: Job, episode_id: UUID, now: datetime, run_after: datetime
    ) -> bool:
        """Replace the held lease with an equivalent job scheduled for later."""
