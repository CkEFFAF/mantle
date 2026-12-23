"""Sources, evidence and storage contracts for durable memory episodes."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, derive, origin

from .jobs_protocol import JobDraft
from .memory_protocol import Embedding
from .protocol import Owner

type EpisodeKind = Literal["conversation", "run", "agent_session", "import"]
type EpisodeStatus = Literal["active", "archived"]
type EpisodeCursor = tuple[datetime, UUID]
CLOSE_EPISODE = "episode.close"
EPISODE_IDLE_SECONDS = 1800
MAX_EPISODE_TITLE = 120
MAX_EPISODE_SUMMARY = 4000
MAX_EVIDENCE = 48
MAX_REQUEST = 600
MAX_TRANSCRIPT_BYTES = 48_000


class EpisodeNotIdle(RuntimeError):
    """An unfinished run may still be using the ACP session."""


@dataclass(frozen=True, slots=True)
class EpisodeTarget:
    kind: EpisodeKind
    source_id: UUID
    revision: int | None = None
    after_id: UUID | None = None
    through_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class EpisodeEvidence:
    message_id: UUID | None
    role: str
    text: str
    at: datetime
    trust: TrustLevel
    # Names only label the text for a model: a rename must not invalidate the evidence.
    speaker: str | None = field(default=None, compare=False)
    """The bot that wrote the message, or the one a user's message was handed to."""
    bot_scope: str | None = None
    """That bot's private scope. Unset when a user's message went to several bots."""
    request: str | None = None
    """What another bot asked for, when the message answers a handoff."""
    requested_by: str | None = field(default=None, compare=False)

    account: str | None = field(default=None, compare=False)
    """Someone else in a group chat, or the owner of the bot that spoke. Never the user."""

    def labels(self) -> dict[str, str]:
        """Who said it and why, for a transcript. Content still needs trust labelling."""
        if self.account:
            return {"speaker": self.account if self.role == "user" else f"{self.account}'s bot"}
        named = {"speaker" if self.role == "assistant" else "to": self.speaker}
        named |= {"requested_by": self.requested_by}
        return {key: name for key, name in named.items() if name}


@dataclass(frozen=True, slots=True)
class EpisodeBatch:
    target: EpisodeTarget
    owner: Owner
    scope_id: str
    conversation_id: UUID | None
    revision: int | None
    evidence: tuple[EpisodeEvidence, ...]


@dataclass(frozen=True, slots=True)
class EpisodeDraft:
    id: UUID
    first: int
    last: int
    title: str
    summary: str
    model_trust: TrustLevel


@dataclass(frozen=True, slots=True)
class Episode:
    id: UUID
    owner: Owner
    scope_id: str
    source_kind: EpisodeKind
    source_id: UUID
    started_at: datetime
    ended_at: datetime
    title: str
    summary: str
    message_ids: tuple[UUID, ...]
    trust: TrustLevel
    provenance: JsonObject
    status: EpisodeStatus
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime


def materialize_episodes(
    batch: EpisodeBatch, drafts: Sequence[EpisodeDraft], now: datetime
) -> tuple[Episode, ...]:
    episodes = []
    first = 0
    for draft in drafts:
        if draft.first != first or not draft.first <= draft.last < len(batch.evidence):
            raise ValueError("Episode cuts must cover the supplied evidence in order")
        evidence = batch.evidence[draft.first : draft.last + 1]
        # The summarizer receives the whole batch, including neighboring topic cuts.
        levels = [draft.model_trust, *(item.trust for item in batch.evidence)]
        episodes.append(
            Episode(
                draft.id,
                batch.owner,
                batch.scope_id,
                batch.target.kind,
                batch.target.source_id,
                min(item.at for item in evidence),
                max(item.at for item in evidence),
                draft.title,
                draft.summary,
                tuple(item.message_id for item in evidence if item.message_id is not None),
                derive(levels),
                origin("provider", f"episode:{draft.id}"),
                "active",
                None,
                now,
                now,
            )
        )
        first = draft.last + 1
    if first != len(batch.evidence):
        raise ValueError("Episode cuts must cover every supplied message")
    return tuple(episodes)


def close_episode_job(owner_id: UUID, target: EpisodeTarget, now: datetime) -> JobDraft:
    key = f"{CLOSE_EPISODE}:{target.kind}:{target.source_id}"
    payload = {"source_kind": target.kind, "source_id": str(target.source_id)}
    if target.kind == "conversation":
        assert target.revision is not None and target.through_id is not None
        after = "start" if target.after_id is None else str(target.after_id)
        key += f":{target.revision}:{after}:{target.through_id}"
        payload.update(
            revision=str(target.revision), after_id=after, through_id=str(target.through_id)
        )
    else:
        if target.after_id is not None:
            key += f":{target.after_id}"
            payload["after_id"] = str(target.after_id)
        if target.revision is not None:
            key += f":rev:{target.revision}"
            payload["revision"] = str(target.revision)
    return JobDraft("background", CLOSE_EPISODE, now, key, owner_id, payload)


class EpisodeStore(Protocol):
    async def batch(
        self, ctx: TenantContext, target: EpisodeTarget, idle_before: datetime
    ) -> EpisodeBatch | None: ...

    async def save_batch(
        self,
        ctx: TenantContext,
        batch: EpisodeBatch,
        drafts: Sequence[EpisodeDraft],
        now: datetime,
        idle_before: datetime,
    ) -> tuple[Episode, ...]:
        """Publish a complete set of slices if the source and coverage still match."""
        ...

    async def get(
        self, ctx: TenantContext, episode_id: UUID, *, include_archived: bool = False
    ) -> Episode | None: ...

    async def page(
        self,
        ctx: TenantContext,
        *,
        scope: str | None = None,
        query: str | None = None,
        before: EpisodeCursor | None = None,
        limit: int = 20,
        scope_patterns: tuple[str, ...] | None = None,
        blocked_patterns: tuple[str, ...] = (),
    ) -> list[Episode]: ...

    async def evidence(
        self, ctx: TenantContext, episode_id: UUID
    ) -> tuple[EpisodeEvidence, ...]: ...

    async def waiting_embeddings(self, ctx: TenantContext, model: str) -> int:
        """How many of the caller's current episodes the semantic index does not cover yet."""
        ...

    async def store_embedding(
        self, ctx: TenantContext, episode_id: UUID, embedding: Embedding, now: datetime
    ) -> bool: ...
