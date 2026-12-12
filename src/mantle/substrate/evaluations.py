"""Personal evaluations. Capture and queue changes inside the originating transaction."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database, DatabaseUnitOfWork
from .evaluations_protocol import (
    BATCH_SIZE,
    CaseSource,
    EvaluationCase,
    EvaluationMetrics,
    EvaluationPage,
    EvaluationRun,
    EvaluationSignals,
    Trigger,
    WeeklyScore,
    evaluation_job,
    nightly_job,
)
from .jobs import PostgresJobQueue
from .jobs_protocol import Job
from .protocol import UnitOfWork
from .registry import tenant_query

_SIGNALS = """
    WITH traces AS MATERIALIZED (
       SELECT run_id, tokens, used_item_ids, created_at FROM public.context_traces
       WHERE owner_id=$1 AND owner_kind='user' AND created_at BETWEEN $2 AND $3
    ), uses AS (
       SELECT m.id, t.created_at,
              lead(t.created_at) OVER (PARTITION BY m.id ORDER BY t.created_at, t.run_id) AS next_use
       FROM traces t CROSS JOIN LATERAL unnest(t.used_item_ids) AS used(id)
       JOIN public.memory_items m ON m.id=used.id AND m.owner_id=$1 AND m.owner_kind='user'
    ), usage_totals AS (
       SELECT count(*) AS uses, count(*) FILTER (WHERE EXISTS (
           SELECT 1 FROM public.memory_lineage l
           WHERE l.owner_id=$1 AND l.owner_kind='user' AND l.memory_id=u.id
             AND l.op='archive' AND l.actor->>'kind'='user' AND l.undone_by IS NULL
             AND l.created_at BETWEEN u.created_at AND $3
             AND (u.next_use IS NULL OR l.created_at < u.next_use)
       )) AS wrong
       FROM uses u
    ), questions AS (
       SELECT (created_at AT TIME ZONE 'UTC')::date AS day, count(*) AS total
       FROM public.memory_questions
       WHERE owner_kind='user' AND owner_id=$1 AND created_at BETWEEN $2 AND $3
       GROUP BY 1
    ), daily AS (
       SELECT coalesce(q.total,0) AS total FROM generate_series(0,29) AS d(offset_days)
       LEFT JOIN questions q ON q.day=($2::timestamptz AT TIME ZONE 'UTC')::date+d.offset_days
    )
    SELECT uses, wrong,
           (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY total) FROM daily) AS questions_median,
           (SELECT sum(total)::int FROM daily) AS questions,
           (SELECT count(*) FROM traces) AS contexts,
           (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY tokens) FROM traces) AS tokens_median,
           (SELECT tokens FROM traces ORDER BY created_at DESC, run_id DESC LIMIT 1) AS tokens_latest
    FROM usage_totals
"""
_CASES = """
    SELECT * FROM (
    SELECT c.id, c.memory_id, c.created_from, c.created_at, m.scope_id,
           coalesce(c.input->>'query', left(m.content, 2000)) AS query,
           c.created_from='user' AND row_number() OVER (
             PARTITION BY c.created_from,lower(btrim(regexp_replace(c.input->>'query','[[:space:]]+',' ','g')))
             ORDER BY c.id DESC)=1 AS independent
    FROM public.eval_cases c
    JOIN public.memory_items m ON (m.owner_id,m.owner_kind,m.id)=(c.owner_id,c.owner_kind,c.memory_id)
    WHERE c.owner_id=$1 AND c.owner_kind='user' AND c.suite='personal'
      AND m.status <> 'deleted'
      AND ($3::timestamptz IS NULL OR (
        c.created_at <= $3 AND (c.created_from='feedback'
            OR (m.status='active' AND (m.valid_until IS NULL OR m.valid_until > $3)))))
    ) ranked WHERE ($2::uuid IS NULL OR id < $2)
    ORDER BY id DESC LIMIT $4
"""
_INSERT = """
    INSERT INTO public.eval_cases
      (owner_kind,owner_id,id,suite,input,expected,created_from,memory_id,message_id,lineage_id,created_at)
    SELECT 'user', $1, $2, 'personal', $3::jsonb, $4::jsonb, $5, m.id, $6, $7, $8
    FROM public.memory_items m
    WHERE m.owner_kind='user' AND m.owner_id=$1 AND m.id=$9
      AND (($5='feedback' AND m.status='archived') OR
           ($5<>'feedback' AND m.status='active' AND (m.valid_until IS NULL OR m.valid_until>$8)))
    FOR SHARE OF m ON CONFLICT DO NOTHING RETURNING id
"""
_REPEATED = """
    SELECT id FROM public.memory_items
    WHERE owner_kind='user' AND owner_id=$1 AND scope_id=$2 AND status='active'
      AND (valid_until IS NULL OR valid_until>$3)
      AND lower(rtrim(btrim(content), '。.!！')) = lower($4)
    ORDER BY id LIMIT 2 FOR SHARE
"""
_START = """
    INSERT INTO public.eval_runs (owner_kind, owner_id, id, suite, config, metrics, started_at)
    SELECT 'user',$1,$2,'personal',$3,$4,$5
    WHERE EXISTS (SELECT 1 FROM public.eval_cases
                  WHERE owner_kind='user' AND owner_id=$1 AND suite='personal')
    ON CONFLICT DO NOTHING RETURNING id
"""
_RUNS = """
    SELECT id,config,metrics,started_at,ended_at FROM public.eval_runs
    WHERE owner_kind='user' AND owner_id=$1 AND suite='personal'
    ORDER BY started_at DESC, id DESC LIMIT 20
"""
_HEAD = """
    SELECT id,config,metrics,started_at,ended_at FROM public.eval_runs
    WHERE owner_kind='user' AND owner_id=$1 AND id=$2 AND suite='personal'
      AND ended_at IS NULL AND cursor_id IS NOT DISTINCT FROM $3::uuid
"""
_ADVANCE = """
    UPDATE public.eval_runs SET metrics=$4,cursor_id=$5,ended_at=$6
    WHERE owner_kind='user' AND owner_id=$1 AND id=$2 AND suite='personal'
      AND ended_at IS NULL AND cursor_id IS NOT DISTINCT FROM $3::uuid
    RETURNING id
"""


def _case(row: asyncpg.Record) -> EvaluationCase:
    return EvaluationCase(
        row["id"],
        row["memory_id"],
        row["scope_id"],
        row["query"],
        cast(CaseSource, row["created_from"]),
        row["created_at"],
    )


def _run(row: asyncpg.Record) -> EvaluationRun:
    return EvaluationRun(
        row["id"],
        row["config"]["trigger"],
        EvaluationMetrics(**row["metrics"]),
        row["started_at"],
        row["ended_at"],
    )


async def capture_case(
    db: Database,
    ctx: TenantContext,
    unit: DatabaseUnitOfWork,
    case_id: UUID,
    memory_id: UUID,
    source: CaseSource,
    query: str | None,
    now: datetime,
    *,
    message_id: UUID | None = None,
    lineage_id: UUID | None = None,
) -> bool:
    conn = unit.connection_for(db, ctx)
    inserted = await conn.fetchval(
        _INSERT,
        ctx.user_id,
        case_id,
        {"query": query} if query is not None else {},
        {"memory_id": str(memory_id), "include": source != "feedback"},
        source,
        message_id,
        lineage_id,
        now,
        memory_id,
    )
    if inserted is None:
        return False
    await PostgresJobQueue(db).enqueue(nightly_job(ctx.user_id, now), now, work=unit)
    return True


async def capture_repeat(
    db: Database,
    ctx: TenantContext,
    unit: DatabaseUnitOfWork,
    case_id: UUID,
    scope_id: str,
    message_id: UUID,
    statement: str,
    now: datetime,
) -> None:
    conn = unit.connection_for(db, ctx)
    found = await conn.fetch(_REPEATED, ctx.user_id, scope_id, now, statement)
    if len(found) == 1:
        await capture_case(
            db, ctx, unit, case_id, found[0]["id"], "repeat", statement, now, message_id=message_id
        )


class PostgresEvaluationStore:
    def __init__(self, database: Database) -> None:
        self._db = database
        self._jobs = PostgresJobQueue(database)

    @tenant_query
    async def signals(self, ctx: TenantContext, now: datetime) -> EvaluationSignals:
        start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=29
        )
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SIGNALS, ctx.user_id, start, now)
        assert row is not None
        return EvaluationSignals(**dict(row))

    @tenant_query
    async def cases(
        self, ctx: TenantContext, *, before: UUID | None = None, limit: int = 100
    ) -> list[EvaluationCase]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_CASES, ctx.user_id, before, None, max(1, min(limit, 201)))
        return [_case(row) for row in rows]

    @tenant_query
    async def add(
        self,
        ctx: TenantContext,
        case_id: UUID,
        memory_id: UUID,
        query: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        if not query.strip() or len(query) > 2000 or "\x00" in query:
            raise ValueError("Invalid evaluation query")
        async with self._db.unit_of_work(ctx, work) as unit:
            return await capture_case(
                self._db, ctx, unit, case_id, memory_id, "user", query.strip(), now
            )

    @tenant_query
    async def remove(self, ctx: TenantContext, case_id: UUID) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            removed = await conn.fetchval(
                "DELETE FROM public.eval_cases WHERE owner_kind='user' AND owner_id=$1 AND id=$2 "
                "AND suite='personal' RETURNING id",
                ctx.user_id,
                case_id,
            )
        return removed is not None

    @tenant_query
    async def start(
        self,
        ctx: TenantContext,
        run_id: UUID,
        now: datetime,
        *,
        trigger: Trigger = "manual",
        work: UnitOfWork | None = None,
    ) -> bool:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            created = await conn.fetchval(
                _START,
                ctx.user_id,
                run_id,
                {"trigger": trigger, "retrieval": "text", "k": 5},
                asdict(EvaluationMetrics()),
                now,
            )
            if created is None:
                return False
            await self._jobs.enqueue(evaluation_job(ctx.user_id, run_id, now), now, work=unit)
            await self._jobs.enqueue(nightly_job(ctx.user_id, now), now, work=unit)
        return True

    @tenant_query
    async def runs(self, ctx: TenantContext) -> list[EvaluationRun]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_RUNS, ctx.user_id)
        return [_run(row) for row in rows]

    @tenant_query
    async def page(
        self, ctx: TenantContext, run_id: UUID, cursor: UUID | None
    ) -> EvaluationPage | None:
        async with self._db.tenant_transaction(ctx) as conn:
            head = await conn.fetchrow(_HEAD, ctx.user_id, run_id, cursor)
            if head is None:
                return None
            run = _run(head)
            rows = await conn.fetch(_CASES, ctx.user_id, cursor, run.started_at, BATCH_SIZE + 1)
        return EvaluationPage(
            run,
            cursor,
            tuple(_case(row) for row in rows[:BATCH_SIZE]),
            len(rows) > BATCH_SIZE,
            frozenset(row["id"] for row in rows[:BATCH_SIZE] if row["independent"]),
        )

    @tenant_query
    async def advance(
        self, ctx: TenantContext, page: EvaluationPage, metrics: EvaluationMetrics, now: datetime
    ) -> bool:
        next_id = page.cases[-1].id if page.more else None
        async with self._db.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._db, ctx)
            changed = await conn.fetchval(
                _ADVANCE,
                ctx.user_id,
                page.run.id,
                page.cursor,
                asdict(metrics),
                next_id,
                None if page.more else now,
            )
            if changed is None:
                return False
            if next_id is not None:
                await self._jobs.enqueue(
                    evaluation_job(ctx.user_id, page.run.id, now, next_id), now, work=unit
                )
        return True


class PostgresWeeklyStore:
    """Instance metrics only. No tenant is impersonated to write a public result."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def record(self, job: Job, result: WeeklyScore) -> bool:
        if not result.matches(job):
            return False
        async with self._database.unscoped_transaction() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT admin.record_longmemeval($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                    job.id,
                    job.attempts,
                    result.id,
                    result.week,
                    result.started_at,
                    result.ended_at,
                    result.recall_ppm,
                    result.previous_ppm,
                    result.hits,
                    result.complete,
                )
            )
