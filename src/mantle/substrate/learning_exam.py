"""PostgreSQL exam store (0061). Every statement is fixed; values are parameters."""

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .learning_exam_protocol import (
    Attempt,
    ExamSession,
    Question,
    QuestionStatus,
    Settlement,
    check_attempt,
)
from .learning_practice import _save_review
from .learning_protocol import LearningConflict, LearningNotFound
from .protocol import UnitOfWork
from .registry import tenant_query

_Q = "id,book_id,chapter_idx,node_id,type,body,answer,hints,explain,status,source,version"
_QS = (
    "SELECT " + _Q + " FROM public.learn_questions WHERE owner_id=$1 AND book_id=$2"
    " AND status=ANY($3::text[]) AND ($4::integer IS NULL OR chapter_idx=$4) ORDER BY chapter_idx, created_at, id LIMIT 500"
)
_QS_ALL = (
    "SELECT q.id,q.book_id,q.chapter_idx,q.node_id,q.type,q.body,q.answer,q.hints,q.explain,"
    "q.status,q.source,q.version FROM public.learn_questions q JOIN public.learn_books b"
    " ON b.owner_id=q.owner_id AND b.owner_kind=q.owner_kind AND b.id=q.book_id"
    " WHERE q.owner_id=$1 AND q.status='approved' AND b.status<>'archived'"
    " ORDER BY q.book_id, q.chapter_idx, q.created_at, q.id LIMIT 2000"
)
_Q_GET = "SELECT " + _Q + " FROM public.learn_questions WHERE owner_id=$1 AND id=$2"
_Q_NEW = (
    "INSERT INTO public.learn_questions(owner_kind,owner_id,id,book_id,chapter_idx,node_id,type,body,"
    "answer,hints,explain,status,source,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$13) RETURNING " + _Q
)
_Q_SET = (
    "UPDATE public.learn_questions SET chapter_idx=$3,node_id=$4,type=$5,body=$6,answer=$7,hints=$8,"
    "explain=$9,status=$10,source=$11,updated_at=$12,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$13 RETURNING " + _Q
)
_Q_VERSION = "SELECT version FROM public.learn_questions WHERE owner_id=$1 AND id=$2"
_BOOK = "SELECT id FROM public.learn_books WHERE owner_id=$1 AND id=$2"
_S = "id,kind,question_ids,book_id,config,state,score,report,started_at,finished_at,version"
_S_GET = "SELECT " + _S + " FROM public.learn_sessions WHERE owner_id=$1 AND id=$2"
_S_LOCK = _S_GET + " FOR NO KEY UPDATE"
_S_LIST = (
    "SELECT "
    + _S
    + " FROM public.learn_sessions WHERE owner_id=$1 ORDER BY started_at DESC, id DESC LIMIT $2"
)
_S_OWN_QUESTIONS = (
    "SELECT count(*) FROM public.learn_questions WHERE owner_id=$1 AND id=ANY($2::uuid[])"
    " AND status='approved' AND ($3::uuid IS NULL OR book_id=$3)"
)
_S_NEW = (
    "INSERT INTO public.learn_sessions(owner_kind,owner_id,id,kind,question_ids,book_id,config,state,"
    "score,report,started_at,finished_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) RETURNING "
    + _S
)
_S_SET = (
    "UPDATE public.learn_sessions SET state=$3,score=$4,report=$5,finished_at=$6,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$7 AND state='running' RETURNING " + _S
)
_S_VERSION = "SELECT version FROM public.learn_sessions WHERE owner_id=$1 AND id=$2"
_A = (
    "id,session_id,question_id,sub_idx,response,tries,hints_used,gave_up,part,score,created_at,"
    "review"
)
_A_LIST = (
    "SELECT " + _A + " FROM public.learn_attempts WHERE owner_id=$1 AND session_id=$2 LIMIT 200"
)
_A_GET = (
    "SELECT " + _A + " FROM public.learn_attempts WHERE owner_id=$1 AND session_id=$2"
    " AND question_id=$3 AND sub_idx=$4"
)
_A_SET = (
    "INSERT INTO public.learn_attempts(owner_kind,owner_id,id,session_id,question_id,sub_idx,response,"
    "tries,hints_used,gave_up,part,score,created_at)"
    " SELECT 'user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12"
    " WHERE EXISTS (SELECT 1 FROM public.learn_sessions"
    " WHERE owner_id=$1 AND id=$3 AND $4=ANY(question_ids))"
    " ON CONFLICT (owner_id,session_id,question_id,sub_idx) DO UPDATE SET response=EXCLUDED.response,"
    "tries=EXCLUDED.tries,hints_used=EXCLUDED.hints_used,gave_up=EXCLUDED.gave_up,part=EXCLUDED.part,"
    "score=EXCLUDED.score,review=NULL RETURNING " + _A
)
_A_BY_ID = "SELECT " + _A + " FROM public.learn_attempts WHERE owner_id=$1 AND id=$2"
# Coach writeback and settlement lock the session before touching any attempt.
_A_REVIEW = (
    "UPDATE public.learn_attempts a SET part=$4,score=$5,review=$6"
    " WHERE a.owner_id=$1 AND a.id=$2 AND a.response IS NOT DISTINCT FROM $3 AND NOT a.gave_up"
    " AND ($7::integer IS NULL OR a.tries=$7) AND ($8::integer IS NULL OR a.hints_used=$8)"
    " AND EXISTS (SELECT 1 FROM public.learn_sessions s WHERE s.owner_id=a.owner_id"
    " AND s.id=a.session_id AND s.state='running') RETURNING " + _A
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _question(r: asyncpg.Record) -> Question:
    return Question(
        r["id"],
        r["book_id"],
        r["chapter_idx"],
        r["node_id"],
        r["type"],
        _json(r["body"]) or {},
        _json(r["answer"]),
        tuple(r["hints"]),
        r["explain"],
        r["status"],
        _json(r["source"]) or {},
        r["version"],
    )


def _session(r: asyncpg.Record) -> ExamSession:
    return ExamSession(
        r["id"],
        r["kind"],
        tuple(r["question_ids"]),
        r["book_id"],
        _json(r["config"]) or {},
        r["state"],
        float(r["score"]) if r["score"] is not None else None,
        _json(r["report"]),
        r["started_at"],
        r["finished_at"],
        r["version"],
    )


def _attempt(r: asyncpg.Record) -> Attempt:
    return Attempt(
        r["id"],
        r["session_id"],
        r["question_id"],
        r["sub_idx"],
        _json(r["response"]),
        r["tries"],
        r["hints_used"],
        r["gave_up"],
        round(float(r["part"]), 4),
        round(float(r["score"]), 4),
        r["created_at"],
        _json(r["review"]),
    )


class PostgresExamStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def questions(
        self,
        ctx: TenantContext,
        book_id: UUID,
        *,
        statuses: tuple[QuestionStatus, ...] = ("approved",),
        chapter_idx: int | None = None,
    ) -> list[Question]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_BOOK, ctx.user_id, book_id) is None:
                raise LearningNotFound
            rows = await conn.fetch(_QS, ctx.user_id, book_id, list(statuses), chapter_idx)
        return [_question(r) for r in rows]

    @tenant_query
    async def all_questions(self, ctx: TenantContext) -> list[Question]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_question(r) for r in await conn.fetch(_QS_ALL, ctx.user_id)]

    @tenant_query
    async def get_question(self, ctx: TenantContext, question_id: UUID) -> Question:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_Q_GET, ctx.user_id, question_id)
        if row is None:
            raise LearningNotFound
        return _question(row)

    @tenant_query
    async def save_question(
        self,
        ctx: TenantContext,
        question: Question,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Question:
        values = (
            question.chapter_idx,
            question.node_id,
            question.type,
            dict(question.body),
            question.answer,
            list(question.hints),
            question.explain,
            question.status,
            dict(question.source),
        )
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _Q_NEW, ctx.user_id, question.id, question.book_id, *values, now
                    )
                else:
                    row = await conn.fetchrow(
                        _Q_SET, ctx.user_id, question.id, *values, now, expected
                    )
                    if row is None:
                        current = await conn.fetchval(_Q_VERSION, ctx.user_id, question.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _question(row)

    @tenant_query
    async def get_session(self, ctx: TenantContext, session_id: UUID) -> ExamSession:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_S_GET, ctx.user_id, session_id)
        if row is None:
            raise LearningNotFound
        return _session(row)

    @tenant_query
    async def sessions(self, ctx: TenantContext, *, limit: int = 50) -> list[ExamSession]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                _session(r) for r in await conn.fetch(_S_LIST, ctx.user_id, max(1, min(limit, 200)))
            ]

    @tenant_query
    async def save_session(
        self,
        ctx: TenantContext,
        session: ExamSession,
        now: datetime,
        *,
        expected: int | None = None,
        settlement: Settlement | None = None,
    ) -> ExamSession:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    owned = await conn.fetchval(
                        _S_OWN_QUESTIONS, ctx.user_id, list(session.question_ids), session.book_id
                    )
                    if owned != len(session.question_ids):
                        raise LearningNotFound
                    row = await conn.fetchrow(
                        _S_NEW,
                        ctx.user_id,
                        session.id,
                        session.kind,
                        list(session.question_ids),
                        session.book_id,
                        dict(session.config),
                        session.state,
                        session.score,
                        session.report,
                        now,
                        session.finished_at,
                    )
                else:
                    row = await conn.fetchrow(
                        _S_SET,
                        ctx.user_id,
                        session.id,
                        session.state,
                        session.score,
                        session.report,
                        session.finished_at,
                        expected,
                    )
                    if row is None:
                        current = await conn.fetchval(_S_VERSION, ctx.user_id, session.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
                    if settlement is not None:
                        # The session CAS and every rating commit or roll back together.
                        # The UPDATE now excludes competing slot writes. A prior writer
                        # may have committed an answer since the report was calculated.
                        slots = await conn.fetch(_A_LIST, ctx.user_id, session.id)
                        settlement.check_attempts([_attempt(r) for r in slots], expected)
                        # Use one node lock order even for overlapping exams.
                        for entry in sorted(settlement.reviews, key=lambda r: r.state.node_id):
                            await _save_review(
                                conn, ctx, entry.state, entry.previous, entry.rating, entry.outcome
                            )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _session(row)

    @tenant_query
    async def attempts(self, ctx: TenantContext, session_id: UUID) -> list[Attempt]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_S_GET, ctx.user_id, session_id) is None:
                raise LearningNotFound
            return [_attempt(r) for r in await conn.fetch(_A_LIST, ctx.user_id, session_id)]

    @tenant_query
    async def get_attempt(self, ctx: TenantContext, attempt_id: UUID) -> Attempt:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_A_BY_ID, ctx.user_id, attempt_id)
        if row is None:
            raise LearningNotFound
        return _attempt(row)

    @tenant_query
    async def review_attempt(
        self,
        ctx: TenantContext,
        attempt_id: UUID,
        response: JsonValue,
        part: float,
        score: float,
        review: JsonObject,
        *,
        expected_submission: tuple[int, int] | None = None,
    ) -> Attempt:
        async with self._db.tenant_transaction(ctx) as conn:
            session_id = await conn.fetchval(
                "SELECT session_id FROM public.learn_attempts WHERE owner_id=$1 AND id=$2",
                ctx.user_id,
                attempt_id,
            )
            if session_id is None:
                raise LearningConflict(0)
            session = await conn.fetchrow(_S_LOCK, ctx.user_id, session_id)
            if session is None or session["state"] != "running":
                raise LearningConflict(session["version"] if session else 0)
            row = await conn.fetchrow(
                _A_REVIEW,
                ctx.user_id,
                attempt_id,
                response,
                part,
                score,
                review,
                *(expected_submission or (None, None)),
            )
        if row is None:
            raise LearningConflict(0)
        return _attempt(row)

    @tenant_query
    async def save_attempt(
        self, ctx: TenantContext, attempt: Attempt, *, clock: Callable[[], datetime] | None = None
    ) -> Attempt:
        async with self._db.tenant_transaction(ctx) as conn:
            session = await conn.fetchrow(_S_LOCK, ctx.user_id, attempt.session_id)
            if session is None or attempt.question_id not in session["question_ids"]:
                raise LearningNotFound
            question = await conn.fetchrow(_Q_GET, ctx.user_id, attempt.question_id)
            if question is None:
                raise LearningNotFound
            before = await conn.fetchrow(
                _A_GET, ctx.user_id, attempt.session_id, attempt.question_id, attempt.sub_idx
            )
            check_attempt(
                _session(session),
                _question(question),
                _attempt(before) if before else None,
                attempt,
                clock,
            )
            try:
                row = await conn.fetchrow(
                    _A_SET,
                    ctx.user_id,
                    attempt.id,
                    attempt.session_id,
                    attempt.question_id,
                    attempt.sub_idx,
                    attempt.response,
                    attempt.tries,
                    attempt.hints_used,
                    attempt.gave_up,
                    attempt.part,
                    attempt.score,
                    attempt.created_at,
                )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(session["version"]) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        if row is None:
            raise LearningNotFound
        return _attempt(row)
