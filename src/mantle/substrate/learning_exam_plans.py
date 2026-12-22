"""PostgreSQL exam plans (0097). The next occurrence is queued in the same transaction."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .events_protocol import EventActor, EventDraft, EventLog
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .learning_exam_plans_protocol import EXAM_DUE, ExamPlan, due_job
from .learning_protocol import LearningConflict, LearningNotFound
from .protocol import Owner
from .registry import tenant_query

_P = (
    "id,kind,enabled,at_time,time_zone,minutes,weekday,book_id,target_date,next_due_at,due_at,"
    "due_count,version"
)
_LIST = "SELECT " + _P + " FROM public.learn_exam_plans WHERE owner_id=$1 ORDER BY kind"
_GET = "SELECT " + _P + " FROM public.learn_exam_plans WHERE owner_id=$1 AND id=$2"
_NEW = (
    "INSERT INTO public.learn_exam_plans(owner_kind,owner_id,id,kind,enabled,at_time,time_zone,"
    "minutes,weekday,book_id,target_date,next_due_at,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$12) RETURNING " + _P
)
_SET = (
    "UPDATE public.learn_exam_plans SET enabled=$4,at_time=$5,time_zone=$6,minutes=$7,weekday=$8,"
    "book_id=$9,target_date=$10,next_due_at=$11,updated_at=$12,version=version+1,due_at=NULL,"
    "due_count=0 WHERE owner_id=$1 AND id=$2 AND kind=$3 AND version=$13 RETURNING " + _P
)
_VERSION = "SELECT version FROM public.learn_exam_plans WHERE owner_id=$1 AND id=$2"
_FIRE = (
    "UPDATE public.learn_exam_plans SET next_due_at=$5,updated_at=$6,"
    "due_at=CASE WHEN $4::integer>0 THEN next_due_at END,due_count=$4::integer"
    " WHERE owner_id=$1 AND id=$2 AND version=$3 AND enabled AND next_due_at=$7 RETURNING " + _P
)
_CLEAR = (
    "UPDATE public.learn_exam_plans SET due_at=NULL,due_count=0,updated_at=$3"
    " WHERE owner_id=$1 AND id=$2 AND due_at IS NOT NULL"
)


def _plan(row: asyncpg.Record) -> ExamPlan:
    return ExamPlan(**dict(row))


class PostgresExamPlanStore:
    def __init__(self, database: Database, events: EventLog) -> None:
        self._db = database
        self._events = events
        self._jobs = PostgresJobQueue(database)

    @tenant_query
    async def list_plans(self, ctx: TenantContext) -> list[ExamPlan]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_plan(row) for row in await conn.fetch(_LIST, ctx.user_id)]

    @tenant_query
    async def get_plan(self, ctx: TenantContext, plan_id: UUID) -> ExamPlan:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, plan_id)
        if row is None:
            raise LearningNotFound
        return _plan(row)

    @tenant_query
    async def save_plan(
        self, ctx: TenantContext, plan: ExamPlan, now: datetime, *, expected: int | None
    ) -> ExamPlan:
        values = (
            plan.enabled,
            plan.at_time,
            plan.time_zone,
            plan.minutes,
            plan.weekday,
            plan.book_id,
            plan.target_date,
            plan.next_due_at,
            now,
        )
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            try:
                if expected is None:
                    row = await conn.fetchrow(_NEW, ctx.user_id, plan.id, plan.kind, *values)
                else:
                    row = await conn.fetchrow(
                        _SET, ctx.user_id, plan.id, plan.kind, *values, expected
                    )
                    if row is None:
                        current = await conn.fetchval(_VERSION, ctx.user_id, plan.id)
                        raise LearningNotFound if current is None else LearningConflict(current)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
            assert row is not None
            saved = _plan(row)
            if saved.next_due_at is not None:
                await self._jobs.enqueue(due_job(ctx, saved), now, work=unit)
        return saved

    @tenant_query
    async def fire(
        self,
        ctx: TenantContext,
        plan: ExamPlan,
        count: int,
        next_due_at: datetime | None,
        now: datetime,
    ) -> bool:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(
                _FIRE, ctx.user_id, plan.id, plan.version, count, next_due_at, now, plan.next_due_at
            )
            if row is None:
                return False
            saved = _plan(row)
            if saved.next_due_at is not None:
                await self._jobs.enqueue(due_job(ctx, saved), now, work=unit)
            if count:
                event = await self._events.append(
                    ctx,
                    EventDraft(
                        Owner.user(ctx.user_id),
                        EventActor("system", None, "internal"),
                        EXAM_DUE,
                        {"user_id": str(ctx.user_id), "plan_id": str(plan.id), "count": count},
                    ),
                    uow=unit,
                )
                await schedule_notice(self._db, unit, now, "learning", plan.id, event.id)
        return True

    @tenant_query
    async def clear_due(self, ctx: TenantContext, plan_id: UUID, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_CLEAR, ctx.user_id, plan_id, now)
