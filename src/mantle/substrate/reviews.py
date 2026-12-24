"""PostgreSQL store for review councils (0111)."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database, DatabaseUnitOfWork
from .duties import _enqueue_task
from .duties_protocol import DutyNotFound, DutyTask
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork
from .registry import tenant_query
from .reviews_protocol import (
    MAX_LENSES,
    OPEN,
    REVIEW_PLAN,
    REVIEW_RUN,
    Council,
    CouncilStatus,
    InvalidReview,
    Lens,
    ReviewConflict,
    ReviewNotFound,
    Seat,
    Session,
    SubjectKind,
    check_seats,
    moved,
    pending,
)

_COLUMNS = (
    "id,scope_id,kind,subject_id,subject_version,title,content,purpose,author_bot_id,"
    "created_at,updated_at,note,status,plan_failed,adopted,version,"
    "previous_id,redo_id,redone_id,redo_failed"
)
_OPEN = (
    "INSERT INTO public.review_councils(owner_kind,owner_id," + _COLUMNS + ")"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)"
    " ON CONFLICT DO NOTHING RETURNING id"
)
_GET = "SELECT " + _COLUMNS + " FROM public.review_councils WHERE owner_id=$1 AND id=$2"
_LOCK = _GET + " FOR NO KEY UPDATE"
_LATEST = (
    "SELECT id FROM public.review_councils WHERE owner_id=$1 AND kind=$2 AND subject_id=$3"
    " ORDER BY created_at DESC,id DESC LIMIT 1"
)
_ANSWERED = (
    "SELECT id FROM public.review_councils WHERE owner_id=$1 AND kind=$2 AND redone_id=$3"
    " ORDER BY created_at DESC,id DESC LIMIT 1"
)
_HANDED = """
    UPDATE public.review_councils SET redo_id=$3,redo_failed=false
    WHERE owner_id=$1 AND id=$2 AND status='adopted' AND redone_id IS NULL
      AND redo_id IS NOT DISTINCT FROM $4 AND redo_failed=($4::uuid IS NOT NULL)
    RETURNING id
"""
_SAVE = """
    UPDATE public.review_councils SET status=$3,version=$4,updated_at=$5,note=$6,plan_failed=$7,
        adopted=$8 WHERE owner_id=$1 AND id=$2
"""
_SEATS = """
    SELECT s.id,s.lens,s.looks_at,s.why,s.bot_id,s.task_id,t.status,t.created_at AS started_at,
        CASE WHEN t.status IN ('done','failed','cancelled') THEN t.updated_at END AS ended_at,
        t.output,t.progress->'duty_executor' AS executor
    FROM public.review_seats s LEFT JOIN public.tasks t
        ON t.owner_id=s.owner_id AND t.owner_kind=s.owner_kind AND t.id=s.task_id
    WHERE s.owner_id=$1 AND s.council_id=$2 ORDER BY s.position
"""
_ADD_SEAT = """
    INSERT INTO public.review_seats
        (owner_kind,owner_id,id,council_id,position,lens,looks_at,why,bot_id,task_id)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9)
"""
_CLEAR = "DELETE FROM public.review_seats WHERE owner_id=$1 AND council_id=$2"
_SEAT_OF = "SELECT council_id FROM public.review_seats WHERE owner_id=$1 AND task_id=$2"
_CANCEL = """
    UPDATE public.tasks SET status='cancelled',duty_lease_id=NULL,duty_lease_until=NULL,
        waiting_on=NULL,waiting_reason=NULL,version=version+1,transition_version=version+1,
        updated_at=$3
    WHERE owner_id=$1 AND kind='duty' AND duty='review.opinion'
      AND status IN ('queued','running','waiting')
      AND id IN (SELECT task_id FROM public.review_seats WHERE owner_id=$1 AND council_id=$2)
"""
_GIVE_UP = """
    UPDATE public.tasks SET status='failed',duty_lease_id=NULL,duty_lease_until=NULL,
        version=version+1,transition_version=version+1,updated_at=$3
    WHERE owner_id=$1 AND id=$2 AND kind='duty' AND duty='review.opinion' AND status='running'
"""
_HISTORY = """
    SELECT adopted FROM public.review_councils
    WHERE owner_id=$1 AND kind=$2 AND adopted IS NOT NULL
    ORDER BY created_at DESC,id DESC LIMIT 20
"""
_LENSES = """
    SELECT id,lens,looks_at,created_at FROM public.review_lenses
    WHERE owner_id=$1 ORDER BY created_at DESC,id DESC
"""
_KEEP = """
    INSERT INTO public.review_lenses(owner_kind,owner_id,id,lens,looks_at,created_at)
    VALUES ('user',$1,$2,$3,$4,$5)
    ON CONFLICT (owner_id,lens) DO UPDATE SET looks_at=excluded.looks_at
"""


def _json(value: object) -> JsonObject | None:
    if value is None:
        return None
    return cast(JsonObject, json.loads(value) if isinstance(value, str) else value)


class PostgresReviewStore:
    def __init__(self, database: Database) -> None:
        self._db = database
        self._jobs = PostgresJobQueue(database)

    async def _council(
        self, conn: Connection, ctx: TenantContext, council_id: UUID, *, lock: bool = False
    ) -> Council:
        row = await conn.fetchrow(_LOCK if lock else _GET, ctx.user_id, council_id)
        if row is None:
            raise ReviewNotFound
        return Council(**{**dict(row), "adopted": _json(row["adopted"])})

    async def _session(self, conn: Connection, ctx: TenantContext, council: Council) -> Session:
        rows = await conn.fetch(_SEATS, ctx.user_id, council.id)
        return Session(
            council,
            tuple(
                Seat(
                    **{
                        **dict(row),
                        "output": _json(row["output"]),
                        "executor": _json(row["executor"]),
                    }
                )
                for row in rows
            ),
        )

    async def _save(self, conn: Connection, ctx: TenantContext, council: Council) -> None:
        await conn.execute(
            _SAVE,
            ctx.user_id,
            council.id,
            council.status,
            council.version,
            council.updated_at,
            council.note,
            council.plan_failed,
            council.adopted,
        )

    async def _plan(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, council: Council, now: datetime
    ) -> None:
        payload = {"council_id": str(council.id), "version": str(council.version)}
        key = f"{REVIEW_PLAN}:{council.id}:{council.version}"
        job = JobDraft("interactive", REVIEW_PLAN, now, key, ctx.user_id, payload)
        await self._jobs.enqueue(job, now, work=unit)

    async def _seat(
        self, conn: Connection, ctx: TenantContext, council_id: UUID, seats: Sequence[Seat]
    ) -> None:
        await conn.execute(_CLEAR, ctx.user_id, council_id)
        try:
            async with conn.transaction():
                for position, seat in enumerate(seats):
                    await conn.execute(
                        _ADD_SEAT,
                        ctx.user_id,
                        seat.id,
                        council_id,
                        position,
                        seat.lens,
                        seat.looks_at,
                        seat.why,
                        seat.bot_id,
                        seat.task_id,
                    )
        except asyncpg.ForeignKeyViolationError:
            raise ReviewNotFound from None
        except (asyncpg.UniqueViolationError, asyncpg.CheckViolationError):
            raise InvalidReview("seats") from None

    async def _enqueue(self, ctx: TenantContext, unit: DatabaseUnitOfWork, task: DutyTask) -> None:
        try:
            await _enqueue_task(self._db, ctx, unit, task, kind=REVIEW_RUN, lane="interactive")
        except DutyNotFound:
            raise ReviewNotFound from None

    @tenant_query
    async def open(self, ctx: TenantContext, council: Council, seats: Sequence[Seat] = ()) -> None:
        c = council
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            added = await conn.fetchval(
                _OPEN,
                ctx.user_id,
                c.id,
                c.scope_id,
                c.kind,
                c.subject_id,
                c.subject_version,
                c.title,
                c.content,
                c.purpose,
                c.author_bot_id,
                c.created_at,
                c.updated_at,
                c.note,
                c.status,
                c.plan_failed,
                c.adopted,
                c.version,
                c.previous_id,
                c.redo_id,
                c.redone_id,
                c.redo_failed,
            )
            if added is None:
                raise ReviewConflict
            if c.status == "planning":
                await self._plan(ctx, unit, c, c.created_at)
            else:
                await self._seat(conn, ctx, c.id, seats)

    @tenant_query
    async def get(self, ctx: TenantContext, council_id: UUID) -> Session:
        async with self._db.tenant_transaction(ctx) as conn:
            return await self._session(conn, ctx, await self._council(conn, ctx, council_id))

    @tenant_query
    async def latest(
        self, ctx: TenantContext, kind: SubjectKind, subject_id: UUID
    ) -> Session | None:
        async with self._db.tenant_transaction(ctx) as conn:
            found = await conn.fetchval(_LATEST, ctx.user_id, kind, subject_id)
            if found is None:
                return None
            return await self._session(conn, ctx, await self._council(conn, ctx, found))

    @tenant_query
    async def answered(
        self, ctx: TenantContext, kind: SubjectKind, subject_id: UUID
    ) -> Session | None:
        async with self._db.tenant_transaction(ctx) as conn:
            found = await conn.fetchval(_ANSWERED, ctx.user_id, kind, subject_id)
            if found is None:
                return None
            return await self._session(conn, ctx, await self._council(conn, ctx, found))

    async def _move(
        self,
        conn: Connection,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        allowed: frozenset[CouncilStatus],
        status: CouncilStatus,
        now: datetime,
    ) -> Council:
        council = await self._council(conn, ctx, council_id, lock=True)
        return moved(council, version, allowed, status, now)

    @tenant_query
    async def planned(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        seats: Sequence[Seat],
        now: datetime,
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            council = await self._move(
                conn, ctx, council_id, version, frozenset(("planning",)), "ready", now
            )
            await self._save(conn, ctx, replace(council, plan_failed=not seats))
            await self._seat(conn, ctx, council_id, seats)

    @tenant_query
    async def replan(
        self, ctx: TenantContext, council_id: UUID, version: int, note: str, now: datetime
    ) -> Session:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            council = await self._move(
                conn, ctx, council_id, version, frozenset(("ready",)), "planning", now
            )
            council = replace(council, note=note, plan_failed=False)
            await self._save(conn, ctx, council)
            await self._plan(ctx, unit, council, now)
            return await self._session(conn, ctx, council)

    @tenant_query
    async def start(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        note: str,
        seats: Sequence[Seat],
        tasks: Sequence[DutyTask],
        now: datetime,
    ) -> Session:
        check_seats(seats, tasks)
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            council = await self._move(
                conn,
                ctx,
                council_id,
                version,
                frozenset(("planning", "ready")),
                "reviewing",
                now,
            )
            council = replace(council, note=note)
            await self._save(conn, ctx, council)
            for task in tasks:
                await self._enqueue(ctx, unit, task)
            await self._seat(conn, ctx, council_id, seats)
            return await self._session(conn, ctx, council)

    @tenant_query
    async def retry(
        self, ctx: TenantContext, council_id: UUID, seat_id: UUID, task: DutyTask, now: datetime
    ) -> Session:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            council = await self._council(conn, ctx, council_id, lock=True)
            council = moved(
                council, council.version, frozenset(("reviewing", "done")), "reviewing", now
            )
            before = await self._session(conn, ctx, council)
            seat = next((seat for seat in before.seats if seat.id == seat_id), None)
            if seat is None or seat.bot_id != task.bot_id:
                raise ReviewNotFound
            if seat.status != "failed":
                raise ReviewConflict
            try:
                async with conn.transaction():
                    await self._save(conn, ctx, council)
            except asyncpg.UniqueViolationError:  # A newer council on this content is open.
                raise ReviewConflict from None
            await self._enqueue(ctx, unit, task)
            await conn.execute(
                "UPDATE public.review_seats SET task_id=$3 WHERE owner_id=$1 AND id=$2",
                ctx.user_id,
                seat_id,
                task.id,
            )
            return await self._session(conn, ctx, council)

    @tenant_query
    async def settle(
        self, ctx: TenantContext, task_id: UUID, now: datetime, *, give_up: bool = False
    ) -> bool:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            council_id = await conn.fetchval(_SEAT_OF, ctx.user_id, task_id)
            if council_id is None:
                return False
            # The council first, as in every other change: the last two seats end one by one.
            council = await self._council(conn, ctx, council_id, lock=True)
            if give_up:
                await conn.execute(_GIVE_UP, ctx.user_id, task_id, now)
            if council.status != "reviewing":
                return False
            seats = (await self._session(conn, ctx, council)).seats
            if pending(seats):
                return False
            council = moved(council, council.version, frozenset(("reviewing",)), "done", now)
            await self._save(conn, ctx, council)
            await schedule_notice(self._db, unit, now, "review", council_id)
            return True

    @tenant_query
    async def stop(
        self, ctx: TenantContext, council_id: UUID, version: int, now: datetime
    ) -> Session:
        async with self._db.tenant_transaction(ctx) as conn:
            council = await self._move(conn, ctx, council_id, version, OPEN, "stopped", now)
            await self._save(conn, ctx, council)
            await conn.execute(_CANCEL, ctx.user_id, council_id, now)
            return await self._session(conn, ctx, council)

    @tenant_query
    async def adopt(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        adopted: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Session:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            council = await self._move(
                conn,
                ctx,
                council_id,
                version,
                frozenset(("reviewing", "done", "stopped")),
                "adopted",
                now,
            )
            council = replace(council, adopted=adopted)
            await self._save(conn, ctx, council)
            await conn.execute(_CANCEL, ctx.user_id, council_id, now)
            return await self._session(conn, ctx, council)

    @tenant_query
    async def handed(
        self,
        ctx: TenantContext,
        council_id: UUID,
        task_id: UUID,
        *,
        after: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if not await conn.fetchval(_HANDED, ctx.user_id, council_id, task_id, after):
                raise ReviewConflict

    @tenant_query
    async def history(self, ctx: TenantContext, kind: SubjectKind) -> list[JsonObject]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_HISTORY, ctx.user_id, kind)
        return [cast(JsonObject, _json(row["adopted"])) for row in rows]

    @tenant_query
    async def lenses(self, ctx: TenantContext) -> list[Lens]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LENSES, ctx.user_id)
        return [Lens(**dict(row)) for row in rows]

    @tenant_query
    async def keep(self, ctx: TenantContext, lens: Lens) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            kept = {row["lens"] for row in await conn.fetch(_LENSES, ctx.user_id)}
            if lens.lens not in kept and len(kept) >= MAX_LENSES:
                raise ReviewConflict
            await conn.execute(
                _KEEP, ctx.user_id, lens.id, lens.lens, lens.looks_at, lens.created_at
            )

    @tenant_query
    async def forget(self, ctx: TenantContext, lens_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            gone = await conn.fetchval(
                "DELETE FROM public.review_lenses WHERE owner_id=$1 AND id=$2 RETURNING id",
                ctx.user_id,
                lens_id,
            )
        if gone is None:
            raise ReviewNotFound
