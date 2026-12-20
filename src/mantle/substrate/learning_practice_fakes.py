"""In-memory practice store with the same behaviour as ``PostgresPracticeStore``."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_practice_protocol import Evidence, Feynman, Interview, ReviewState, check_review
from .learning_protocol import LearningConflict, LearningNotFound


class InMemoryPracticeStore:
    def __init__(self, nodes: set[tuple[UUID, UUID]] | None = None) -> None:
        self.nodes = nodes if nodes is not None else set()
        """(owner, node_id) pairs that exist in the knowledge web."""
        self._reviews: dict[tuple[UUID, UUID], ReviewState] = {}
        self._feynman: dict[tuple[UUID, UUID], Feynman] = {}
        self._interviews: dict[tuple[UUID, UUID], Interview] = {}
        self._evidence: dict[tuple[UUID, UUID], Evidence] = {}

    def _own(self, ctx: TenantContext, node_id: UUID) -> None:
        if (ctx.user_id, node_id) not in self.nodes:
            raise LearningNotFound

    async def reviews(
        self, ctx: TenantContext, node_ids: tuple[UUID, ...] | None = None
    ) -> list[ReviewState]:
        return [
            r
            for (owner, nid), r in self._reviews.items()
            if owner == ctx.user_id and (node_ids is None or nid in node_ids)
        ]

    async def save_review(
        self,
        ctx: TenantContext,
        state: ReviewState,
        *,
        expected: ReviewState | None = None,
        evidence: Evidence | None = None,
    ) -> ReviewState:
        self._own(ctx, state.node_id)
        current = self._reviews.get((ctx.user_id, state.node_id))
        check_review(current, state, expected, evidence)
        saved = replace(state, history=state.history[-50:])
        if evidence is not None:
            if (ctx.user_id, evidence.id) in self._evidence:
                raise LearningConflict(current.reps if current else 0)
            self._evidence[ctx.user_id, evidence.id] = evidence
        self._reviews[(ctx.user_id, state.node_id)] = saved
        return saved

    async def enqueue(self, ctx: TenantContext, node_id: UUID, now: datetime) -> ReviewState:
        self._own(ctx, node_id)
        key = (ctx.user_id, node_id)
        current = self._reviews.get(key, ReviewState(node_id))
        saved = replace(current, due_at=min(current.due_at or now, now))
        self._reviews[key] = saved
        return saved

    async def feynman(self, ctx: TenantContext, node_id: UUID) -> Feynman | None:
        return next(
            (
                f
                for (owner, _), f in self._feynman.items()
                if owner == ctx.user_id and f.node_id == node_id
            ),
            None,
        )

    async def get_feynman(self, ctx: TenantContext, feynman_id: UUID) -> Feynman:
        found = self._feynman.get((ctx.user_id, feynman_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_feynman(
        self, ctx: TenantContext, item: Feynman, now: datetime, *, expected: int | None = None
    ) -> Feynman:
        self._own(ctx, item.node_id)
        key = (ctx.user_id, item.id)
        current = self._feynman.get(key)
        if expected is None:
            if current is not None or await self.feynman(ctx, item.node_id) is not None:
                raise LearningConflict(1)
            saved = replace(item, version=1)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(item, version=expected + 1, attempts=item.attempts[-20:])
        self._feynman[key] = saved
        return saved

    async def get_interview(self, ctx: TenantContext, interview_id: UUID) -> Interview:
        found = self._interviews.get((ctx.user_id, interview_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_interview(
        self, ctx: TenantContext, item: Interview, now: datetime, *, expected: int | None = None
    ) -> Interview:
        self._own(ctx, item.node_id)
        key = (ctx.user_id, item.id)
        current = self._interviews.get(key)
        if expected is None:
            if current is not None:
                raise LearningConflict(1)
            saved = replace(item, version=1)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(item, version=expected + 1)
        self._interviews[key] = saved
        return saved

    async def add_evidence(self, ctx: TenantContext, item: Evidence) -> Evidence:
        self._own(ctx, item.node_id)
        self._evidence[(ctx.user_id, item.id)] = item
        return item

    async def evidence(
        self, ctx: TenantContext, node_ids: tuple[UUID, ...] | None = None
    ) -> list[Evidence]:
        found = [
            e
            for (owner, _), e in self._evidence.items()
            if owner == ctx.user_id and (node_ids is None or e.node_id in node_ids)
        ]
        return sorted(found, key=lambda e: (e.at.timestamp() if e.at else 0.0, str(e.id)))
