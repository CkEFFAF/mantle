"""PostgreSQL practice store (0060). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .learning_practice_protocol import Evidence, Feynman, Interview, ReviewState, check_review
from .learning_protocol import LearningConflict, LearningNotFound
from .registry import tenant_query

_REVIEW = "node_id,stability,difficulty,last_review_at,due_at,reps,lapses,history"
_REVIEW_LOCK = "SELECT id FROM public.learn_nodes WHERE owner_id=$1 AND id=$2 FOR NO KEY UPDATE"
_ENQUEUE = (
    "INSERT INTO public.learn_reviews AS r(owner_kind,owner_id,node_id,due_at)"
    " VALUES ('user',$1,$2,$3) ON CONFLICT (owner_id,owner_kind,node_id)"
    " DO UPDATE SET due_at=LEAST(r.due_at,EXCLUDED.due_at) RETURNING " + _REVIEW
)
_REVIEWS = (
    "SELECT " + _REVIEW + " FROM public.learn_reviews WHERE owner_id=$1"
    " AND ($2::uuid[] IS NULL OR node_id=ANY($2::uuid[])) LIMIT 5000"
)
_REVIEW_SET = (
    "INSERT INTO public.learn_reviews(owner_kind,owner_id,node_id,stability,difficulty,"
    "last_review_at,due_at,reps,lapses,history) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9)"
    " ON CONFLICT (owner_id,owner_kind,node_id) DO UPDATE SET stability=EXCLUDED.stability,"
    "difficulty=EXCLUDED.difficulty,last_review_at=EXCLUDED.last_review_at,due_at=EXCLUDED.due_at,"
    "reps=EXCLUDED.reps,lapses=EXCLUDED.lapses,history=EXCLUDED.history RETURNING " + _REVIEW
)
_FEYNMAN = "id,node_id,question,chain,attempts,version"
_FEYNMAN_NODE = "SELECT " + _FEYNMAN + " FROM public.learn_feynman WHERE owner_id=$1 AND node_id=$2"
_FEYNMAN_GET = "SELECT " + _FEYNMAN + " FROM public.learn_feynman WHERE owner_id=$1 AND id=$2"
_FEYNMAN_NEW = (
    "INSERT INTO public.learn_feynman(owner_kind,owner_id,id,node_id,question,chain,attempts,"
    "created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$7) RETURNING " + _FEYNMAN
)
_FEYNMAN_SET = (
    "UPDATE public.learn_feynman SET question=$3,chain=$4,attempts=$5,updated_at=$6,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$7 RETURNING " + _FEYNMAN
)
_FEYNMAN_VERSION = "SELECT version FROM public.learn_feynman WHERE owner_id=$1 AND id=$2"
_INTERVIEW = "id,node_id,question,chain,turns,covered,passed,finished_at,version"
_INTERVIEW_GET = (
    "SELECT " + _INTERVIEW + " FROM public.learn_interviews WHERE owner_id=$1 AND id=$2"
)
_INTERVIEW_NEW = (
    "INSERT INTO public.learn_interviews(owner_kind,owner_id,id,node_id,question,chain,turns,"
    "covered,passed,finished_at,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$10) RETURNING " + _INTERVIEW
)
_INTERVIEW_SET = (
    "UPDATE public.learn_interviews SET turns=$3,covered=$4,passed=$5,finished_at=$6,updated_at=$7,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _INTERVIEW
)
_INTERVIEW_VERSION = "SELECT version FROM public.learn_interviews WHERE owner_id=$1 AND id=$2"
_EVIDENCE = "id,node_id,kind,ref,at"
_EVIDENCE_NEW = (
    "INSERT INTO public.learn_evidence(owner_kind,owner_id,id,node_id,kind,ref,at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6) RETURNING " + _EVIDENCE
)
_EVIDENCE_LIST = (
    "SELECT " + _EVIDENCE + " FROM public.learn_evidence WHERE owner_id=$1"
    " AND ($2::uuid[] IS NULL OR node_id=ANY($2::uuid[])) ORDER BY at, id LIMIT 10000"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _review(r: asyncpg.Record) -> ReviewState:
    return ReviewState(
        r["node_id"],
        float(r["stability"]),
        float(r["difficulty"]),
        r["last_review_at"],
        r["due_at"],
        r["reps"],
        r["lapses"],
        tuple(_json(r["history"]) or ()),
    )


def _feynman(r: asyncpg.Record) -> Feynman:
    return Feynman(
        r["id"],
        r["node_id"],
        r["question"],
        tuple(_json(r["chain"]) or ()),
        tuple(_json(r["attempts"]) or ()),
        r["version"],
    )


def _interview(r: asyncpg.Record) -> Interview:
    return Interview(
        r["id"],
        r["node_id"],
        r["question"],
        tuple(_json(r["chain"]) or ()),
        tuple(_json(r["turns"]) or ()),
        tuple(r["covered"]),
        r["passed"],
        r["finished_at"],
        r["version"],
    )


def _evidence(r: asyncpg.Record) -> Evidence:
    return Evidence(r["id"], r["node_id"], r["kind"], _json(r["ref"]) or {}, r["at"])


async def _save_review(
    conn: Connection,
    ctx: TenantContext,
    state: ReviewState,
    expected: ReviewState | None,
    evidence: Evidence | None,
    outcome: Evidence | None = None,
) -> ReviewState:
    # A fresh card has no review row to lock. Serialize both operations
    # on the owned node, then read the schedule in a fresh statement.
    if await conn.fetchval(_REVIEW_LOCK, ctx.user_id, state.node_id) is None:
        raise LearningNotFound
    before = await conn.fetchrow(_REVIEWS, ctx.user_id, [state.node_id])
    current = _review(before) if before else None
    check_review(current, state, expected, evidence)
    try:
        row = await conn.fetchrow(
            _REVIEW_SET,
            ctx.user_id,
            state.node_id,
            state.stability,
            state.difficulty,
            state.last_review_at,
            state.due_at,
            state.reps,
            state.lapses,
            [dict(h) for h in state.history[-50:]],
        )
        for item in (evidence, outcome):
            if item is None:
                continue
            await conn.execute(
                _EVIDENCE_NEW,
                ctx.user_id,
                item.id,
                state.node_id,
                item.kind,
                dict(item.ref),
                item.at,
            )
    except asyncpg.UniqueViolationError:
        raise LearningConflict(current.reps if current else 0) from None
    except asyncpg.ForeignKeyViolationError:
        raise LearningNotFound from None
    assert row is not None
    return _review(row)


class PostgresPracticeStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def reviews(
        self, ctx: TenantContext, node_ids: tuple[UUID, ...] | None = None
    ) -> list[ReviewState]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _REVIEWS, ctx.user_id, list(node_ids) if node_ids is not None else None
            )
        return [_review(r) for r in rows]

    @tenant_query
    async def save_review(
        self,
        ctx: TenantContext,
        state: ReviewState,
        *,
        expected: ReviewState | None = None,
        evidence: Evidence | None = None,
    ) -> ReviewState:
        async with self._db.tenant_transaction(ctx) as conn:
            return await _save_review(conn, ctx, state, expected, evidence)

    @tenant_query
    async def enqueue(self, ctx: TenantContext, node_id: UUID, now: datetime) -> ReviewState:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_REVIEW_LOCK, ctx.user_id, node_id) is None:
                raise LearningNotFound
            row = await conn.fetchrow(_ENQUEUE, ctx.user_id, node_id, now)
        assert row is not None
        return _review(row)

    @tenant_query
    async def feynman(self, ctx: TenantContext, node_id: UUID) -> Feynman | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_FEYNMAN_NODE, ctx.user_id, node_id)
        return _feynman(row) if row else None

    @tenant_query
    async def get_feynman(self, ctx: TenantContext, feynman_id: UUID) -> Feynman:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_FEYNMAN_GET, ctx.user_id, feynman_id)
        if row is None:
            raise LearningNotFound
        return _feynman(row)

    @tenant_query
    async def save_feynman(
        self, ctx: TenantContext, item: Feynman, now: datetime, *, expected: int | None = None
    ) -> Feynman:
        chain = [dict(c) for c in item.chain]
        attempts = [dict(a) for a in item.attempts[-20:]]
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _FEYNMAN_NEW,
                        ctx.user_id,
                        item.id,
                        item.node_id,
                        item.question,
                        chain,
                        attempts,
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _FEYNMAN_SET,
                        ctx.user_id,
                        item.id,
                        item.question,
                        chain,
                        attempts,
                        now,
                        expected,
                    )
                    if row is None:
                        current = await conn.fetchval(_FEYNMAN_VERSION, ctx.user_id, item.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _feynman(row)

    @tenant_query
    async def get_interview(self, ctx: TenantContext, interview_id: UUID) -> Interview:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_INTERVIEW_GET, ctx.user_id, interview_id)
        if row is None:
            raise LearningNotFound
        return _interview(row)

    @tenant_query
    async def save_interview(
        self, ctx: TenantContext, item: Interview, now: datetime, *, expected: int | None = None
    ) -> Interview:
        chain = [dict(c) for c in item.chain]
        turns = [dict(t) for t in item.turns]
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _INTERVIEW_NEW,
                        ctx.user_id,
                        item.id,
                        item.node_id,
                        item.question,
                        chain,
                        turns,
                        list(item.covered),
                        item.passed,
                        item.finished_at,
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _INTERVIEW_SET,
                        ctx.user_id,
                        item.id,
                        turns,
                        list(item.covered),
                        item.passed,
                        item.finished_at,
                        now,
                        expected,
                    )
                    if row is None:
                        current = await conn.fetchval(_INTERVIEW_VERSION, ctx.user_id, item.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _interview(row)

    @tenant_query
    async def add_evidence(self, ctx: TenantContext, item: Evidence) -> Evidence:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _EVIDENCE_NEW,
                    ctx.user_id,
                    item.id,
                    item.node_id,
                    item.kind,
                    dict(item.ref),
                    item.at,
                )
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _evidence(row)

    @tenant_query
    async def evidence(
        self, ctx: TenantContext, node_ids: tuple[UUID, ...] | None = None
    ) -> list[Evidence]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _EVIDENCE_LIST, ctx.user_id, list(node_ids) if node_ids is not None else None
            )
        return [_evidence(r) for r in rows]
