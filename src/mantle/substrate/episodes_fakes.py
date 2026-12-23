"""In-memory episode storage for lifecycle and isolation contract tests."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from mantle.core.grants import scope_matches
from mantle.core.tenancy import TenantContext

from .episodes_protocol import (
    Episode,
    EpisodeBatch,
    EpisodeCursor,
    EpisodeDraft,
    EpisodeEvidence,
    EpisodeTarget,
    materialize_episodes,
)
from .memory_protocol import Embedding
from .protocol import Owner
from .scopes_protocol import can_read


class InMemoryEpisodeStore:
    def __init__(self, sources: Sequence[EpisodeBatch] = ()) -> None:
        self.sources = {(item.owner.id, item.target): item for item in sources}
        self._episodes: dict[UUID, Episode] = {}
        self._evidence: dict[UUID, tuple[EpisodeEvidence, ...]] = {}
        self._embeddings: dict[tuple[UUID, str], Embedding] = {}
        self._closed: set[tuple[UUID, EpisodeTarget]] = set()

    async def batch(
        self, ctx: TenantContext, target: EpisodeTarget, idle_before: datetime
    ) -> EpisodeBatch | None:
        key = (ctx.user_id, target)
        source = self.sources.get(key)
        if source is None or key in self._closed:
            return None
        if (
            target.kind in ("conversation", "agent_session")
            and source.evidence[-1].at > idle_before
        ):
            return None
        return source

    async def save_batch(
        self,
        ctx: TenantContext,
        batch: EpisodeBatch,
        drafts: Sequence[EpisodeDraft],
        now: datetime,
        idle_before: datetime,
    ) -> tuple[Episode, ...]:
        built = materialize_episodes(batch, drafts, now)
        if await self.batch(ctx, batch.target, idle_before) != batch:
            return ()
        self._closed.add((ctx.user_id, batch.target))
        for episode, draft in zip(built, drafts, strict=True):
            self._episodes[episode.id] = episode
            self._evidence[episode.id] = tuple(
                row
                for row in batch.evidence[draft.first : draft.last + 1]
                if row.message_id is not None
            )
        return built

    async def get(
        self, ctx: TenantContext, episode_id: UUID, *, include_archived: bool = False
    ) -> Episode | None:
        episode = self._episodes.get(episode_id)
        if (
            episode is None
            or (episode.status != "active" and not include_archived)
            or not can_read(ctx, episode.owner)
        ):
            return None
        return episode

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
    ) -> list[Episode]:
        found = [
            episode
            for episode in self._episodes.values()
            if can_read(ctx, episode.owner)
            and episode.status == "active"
            and (scope is None or scope_matches(scope + "/**", episode.scope_id))
            and (
                query is None
                or all(
                    term.casefold() in f"{episode.title} {episode.summary}".casefold()
                    for term in query.split()
                )
            )
            and (before is None or (episode.ended_at, episode.id) < before)
            and (
                scope_patterns is None
                or any(scope_matches(p, episode.scope_id) for p in scope_patterns)
            )
            and not any(scope_matches(p, episode.scope_id) for p in blocked_patterns)
        ]
        return sorted(found, key=lambda e: (e.ended_at, e.id), reverse=True)[:limit]

    async def evidence(self, ctx: TenantContext, episode_id: UUID) -> tuple[EpisodeEvidence, ...]:
        return () if await self.get(ctx, episode_id) is None else self._evidence[episode_id]

    async def waiting_embeddings(self, ctx: TenantContext, model: str) -> int:
        return sum(
            episode.owner == Owner.user(ctx.user_id)
            and episode.status == "active"
            and (episode.id, model) not in self._embeddings
            for episode in self._episodes.values()
        )

    async def store_embedding(
        self, ctx: TenantContext, episode_id: UUID, embedding: Embedding, now: datetime
    ) -> bool:
        episode = await self.get(ctx, episode_id, include_archived=True)
        if episode is None or episode.owner != Owner.user(ctx.user_id):
            return False
        self._embeddings[(episode.id, embedding.model)] = embedding
        return True
