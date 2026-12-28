"""PostgreSQL store for commands left running on devices (0116)."""

from collections.abc import Collection
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .background_protocol import (
    MAX_ASKS,
    MAX_TAIL,
    RECENT,
    BackgroundCommand,
    BackgroundMissing,
    Course,
    Ending,
    Read,
    StoppedBy,
    Tracking,
)
from .database import Database
from .protocol import UnitOfWork
from .registry import tenant_query

_COLUMNS = (
    "id,device_id,bot_id,task_id,conversation_id,scope_id,label,command,cwd,started_at,admin,"
    "expected_s,status,exit_code,stopped_by,log_tail,ended_at,checked_at,told_at,wake_task_id,"
    "variant_id,run_id,log_path,epoch,epochs,epoch_at,first_epoch,first_epoch_at,gpus,gpu_name,"
    "records_open,records_at,points,goal,alerts,asks,ask_at,asked_at,analysing,stop_rule_id,trend,"
    "trend_metric,best_step,best_value,after_best,auto_stop"
)
_FROM = "SELECT " + _COLUMNS + " FROM public.background_commands WHERE owner_id=$1"
_START = """
    INSERT INTO public.background_commands
        (owner_kind,owner_id,id,device_id,bot_id,task_id,conversation_id,scope_id,label,command,cwd,
         started_at,admin,expected_s,variant_id,run_id,log_path,epochs,gpus,records_open,
         auto_stop)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20)
"""
_ABANDON = "DELETE FROM public.background_commands WHERE owner_id=$1 AND id=$2 AND status='running'"
_GET = _FROM + " AND id=$2"
_RUNNING_FIRST = " ORDER BY (status='running') DESC,COALESCE(ended_at,started_at) DESC,id LIMIT $3"
_OF_BOT = _FROM + " AND bot_id=$2" + _RUNNING_FIRST
_OF_PROJECT = _FROM + " AND scope_id=$2" + _RUNNING_FIRST
_OF_CHAT = _FROM + " AND conversation_id=$2 AND told_at IS NULL ORDER BY started_at,id"
_OPEN = (
    _FROM
    + """
    AND told_at IS NULL AND (status='running' OR NOT EXISTS (
        SELECT 1 FROM public.tasks t WHERE t.owner_id=$1 AND t.id=background_commands.task_id
            AND t.status='waiting' AND t.waiting_on='user'
    )) ORDER BY started_at,id
"""
)
_STOPPING = """
    UPDATE public.background_commands SET stopped_by=COALESCE(stopped_by,$3),
        analysing=analysing OR $4,
        stop_rule_id=CASE WHEN stopped_by IS NULL THEN $5 ELSE stop_rule_id END
    WHERE owner_id=$1 AND id=$2 AND status='running'
"""
_COURSE = """
    UPDATE public.background_commands SET trend=$3,trend_metric=$4,best_step=$5,best_value=$6,
        after_best=$7,ask_at=CASE WHEN $9 AND $3<>'up' AND trend IS DISTINCT FROM $3
            THEN $8 ELSE ask_at END
    WHERE owner_id=$1 AND id=$2 AND status='running'
        AND (trend,trend_metric,best_step,best_value,after_best)
            IS DISTINCT FROM ($3,$4,$5,$6,$7) RETURNING id
"""
_FINISH = (
    "UPDATE public.background_commands SET status=$3,exit_code=$4,log_tail=$5,ended_at=$6"
    " WHERE owner_id=$1 AND id=$2 AND status='running' RETURNING " + _COLUMNS
)
# The run in the archive follows its experiment (Runs.reconcile), and so does the variant.
_END_RUN = """
    UPDATE public.experiments SET status=$3,finished_at=$4,updated_at=$4
    WHERE owner_id=$1 AND id=$2 AND status='running'
"""
_TRACK = (
    "UPDATE public.background_commands SET variant_id=COALESCE($3,variant_id),"
    "run_id=COALESCE($4,run_id),log_path=COALESCE($5,log_path),epochs=COALESCE($6,epochs)"
    " WHERE owner_id=$1 AND id=$2 RETURNING " + _COLUMNS
)
_REACHED = """
    UPDATE public.background_commands SET epoch=$3,epochs=COALESCE($4,epochs),epoch_at=$5,
        first_epoch=COALESCE(first_epoch,$3),first_epoch_at=COALESCE(first_epoch_at,$5)
    WHERE owner_id=$1 AND id=$2 AND status='running' AND (epoch IS NULL OR epoch<$3) RETURNING id
"""
_RECORDING = _FROM + " AND records_open ORDER BY started_at,id"
_RECORD = (
    "UPDATE public.background_commands SET records_at=$4,points=points+$5,goal=COALESCE($6,goal),"
    "alerts=alerts+$7,asks=(asks||$8::text[])[greatest(1,cardinality(asks||$8::text[])-4):],"
    "ask_at=CASE WHEN cardinality($8::text[])>0 THEN $9 ELSE ask_at END"
    " WHERE owner_id=$1 AND id=$2 AND records_open AND records_at=$3 RETURNING " + _COLUMNS
)
_RECORDED = """
    UPDATE public.background_commands SET records_open=false
    WHERE owner_id=$1 AND id=$2 AND records_open RETURNING id
"""
_ASKED = """
    UPDATE public.background_commands SET asked_at=$3
    WHERE owner_id=$1 AND id=$2 AND ask_at IS NOT NULL AND (asked_at IS NULL OR asked_at<ask_at)
    RETURNING id
"""
_ASK = """
    UPDATE public.background_commands SET ask_at=$4,
        asks=(asks||$3::text)[greatest(1,cardinality(asks)-3):]
    WHERE owner_id=$1 AND id=$2 AND status='running' RETURNING id
"""
_USES = """
    UPDATE public.background_commands SET gpus=$3,gpu_name=$4
    WHERE owner_id=$1 AND id=$2 AND status='running' AND (gpus,gpu_name) IS DISTINCT FROM ($3,$4)
    RETURNING run_id
"""
_RUN_USES = """
    UPDATE public.research_runs SET snapshot=snapshot
        || jsonb_build_object('gpus',to_jsonb($3::smallint[]),'gpu_name',$4::text)
    WHERE owner_id=$1 AND experiment_id=$2 AND end_reason IS NULL
"""
_TELL = """
    UPDATE public.background_commands SET told_at=$3,wake_task_id=$4
    WHERE owner_id=$1 AND id=ANY($2::uuid[]) AND ended_at IS NOT NULL AND told_at IS NULL
    RETURNING id
"""
_CHECKED = """
    UPDATE public.background_commands SET checked_at=$3
    WHERE owner_id=$1 AND id=$2 AND status='running' AND checked_at IS NULL RETURNING id
"""
_WAKE_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended($1, 116))"
# One task can report several ends. Keep their existing references (including older handoffs)
# and also count the tasks for slow commands and questions, which have no end to record yet.
_WAKES = """
    SELECT count(*) FROM (
        SELECT wake_task_id FROM public.background_commands
        WHERE owner_id=$1 AND bot_id=$2 AND told_at>$3 AND wake_task_id IS NOT NULL
        UNION
        SELECT id FROM public.tasks
        WHERE owner_id=$1 AND bot_id=$2 AND created_at>$3
            AND (created_by->>'source'='device.background' OR created_by->>'background_wake'='true')
    ) AS wakes
"""
_MAX_ROWS = 100 + RECENT
_RUN_STATUS = {"done": "finished", "failed": "failed", "stopped": "failed", "lost": "crashed"}


def _row(record: asyncpg.Record) -> BackgroundCommand:
    return BackgroundCommand(
        **{**dict(record), "gpus": tuple(record["gpus"]), "asks": tuple(record["asks"])}
    )


def _recent(rows: list[BackgroundCommand]) -> list[BackgroundCommand]:
    running = [row for row in rows if row.status == "running"]
    return running + [row for row in rows if row.status != "running"][:RECENT]


class PostgresBackgroundWork:
    """Finds whom to look after; everything else is tenant scoped."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def owners(self) -> list[UUID]:
        async with self._db.unscoped_transaction() as conn:
            rows = await conn.fetch("SELECT owner_id FROM admin.background_owners()")
        return [row["owner_id"] for row in rows]


class PostgresBackgroundStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def start(self, ctx: TenantContext, command: BackgroundCommand) -> None:
        c = command
        try:
            async with self._db.tenant_transaction(ctx) as conn:
                await conn.execute(
                    _START,
                    ctx.user_id,
                    c.id,
                    c.device_id,
                    c.bot_id,
                    c.task_id,
                    c.conversation_id,
                    c.scope_id,
                    c.label,
                    c.command,
                    c.cwd,
                    c.started_at,
                    c.admin,
                    c.expected_s,
                    c.variant_id,
                    c.run_id,
                    c.log_path,
                    c.epochs,
                    [*c.gpus],
                    c.records_open,
                    c.auto_stop,
                )
        except asyncpg.ForeignKeyViolationError:
            raise BackgroundMissing from None

    @tenant_query
    async def abandon(self, ctx: TenantContext, command_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_ABANDON, ctx.user_id, command_id)

    @tenant_query
    async def get(self, ctx: TenantContext, command_id: UUID) -> BackgroundCommand | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, command_id)
        return None if row is None else _row(row)

    @tenant_query
    async def of_bot(self, ctx: TenantContext, bot_id: UUID) -> list[BackgroundCommand]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_OF_BOT, ctx.user_id, bot_id, _MAX_ROWS)
        return _recent([_row(row) for row in rows])

    @tenant_query
    async def of_chat(self, ctx: TenantContext, conversation_id: UUID) -> list[BackgroundCommand]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_OF_CHAT, ctx.user_id, conversation_id)
        return [_row(row) for row in rows]

    @tenant_query
    async def of_project(self, ctx: TenantContext, scope_id: str) -> list[BackgroundCommand]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_OF_PROJECT, ctx.user_id, scope_id, _MAX_ROWS)
        return _recent([_row(row) for row in rows])

    @tenant_query
    async def ask(self, ctx: TenantContext, command_id: UUID, text: str, now: datetime) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            return await conn.fetchval(_ASK, ctx.user_id, command_id, text[:500], now) is not None

    @tenant_query
    async def open(self, ctx: TenantContext) -> list[BackgroundCommand]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_row(row) for row in await conn.fetch(_OPEN, ctx.user_id)]

    @tenant_query
    async def stopping(
        self,
        ctx: TenantContext,
        command_id: UUID,
        by: StoppedBy,
        *,
        analyse: bool = False,
        rule_id: UUID | None = None,
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_STOPPING, ctx.user_id, command_id, by, analyse, rule_id)

    @tenant_query
    async def course(
        self, ctx: TenantContext, command_id: UUID, course: Course, now: datetime, *, ask: bool
    ) -> bool:
        c = course
        async with self._db.tenant_transaction(ctx) as conn:
            found = await conn.fetchval(
                _COURSE,
                ctx.user_id,
                command_id,
                c.way,
                c.metric[:128],
                c.best_step,
                c.best_value,
                c.after_best,
                now,
                ask,
            )
        return found is not None

    @tenant_query
    async def finish(
        self, ctx: TenantContext, command_id: UUID, ending: Ending, now: datetime
    ) -> BackgroundCommand | None:
        tail = None if ending.log_tail is None else ending.log_tail[-MAX_TAIL:]
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _FINISH, ctx.user_id, command_id, ending.status, ending.exit_code, tail, now
            )
            if row is not None and row["run_id"] is not None:
                await conn.execute(
                    _END_RUN, ctx.user_id, row["run_id"], _RUN_STATUS[ending.status], now
                )
        return None if row is None else _row(row)

    @tenant_query
    async def track(
        self, ctx: TenantContext, command_id: UUID, tracking: Tracking
    ) -> BackgroundCommand | None:
        t = tracking
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _TRACK, ctx.user_id, command_id, t.variant_id, t.run_id, t.log_path, t.epochs
            )
        return None if row is None else _row(row)

    @tenant_query
    async def reached(
        self, ctx: TenantContext, command_id: UUID, epoch: int, epochs: int | None, now: datetime
    ) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            found = await conn.fetchval(_REACHED, ctx.user_id, command_id, epoch, epochs, now)
        return found is not None

    @tenant_query
    async def recording(self, ctx: TenantContext) -> list[BackgroundCommand]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_row(row) for row in await conn.fetch(_RECORDING, ctx.user_id)]

    @tenant_query
    async def record(
        self, ctx: TenantContext, command_id: UUID, read: Read, now: datetime
    ) -> BackgroundCommand | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _RECORD,
                ctx.user_id,
                command_id,
                read.start,
                read.end,
                read.points,
                read.goal,
                read.alerts,
                list(read.asks[-MAX_ASKS:]),
                now,
            )
        return None if row is None else _row(row)

    @tenant_query
    async def recorded(self, ctx: TenantContext, command_id: UUID) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            return await conn.fetchval(_RECORDED, ctx.user_id, command_id) is not None

    @tenant_query
    async def asked(
        self, ctx: TenantContext, command_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            return await conn.fetchval(_ASKED, ctx.user_id, command_id, now) is not None

    @tenant_query
    async def uses(
        self, ctx: TenantContext, command_id: UUID, gpus: tuple[int, ...], name: str | None
    ) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_USES, ctx.user_id, command_id, [*gpus], name)
            if row is not None and row["run_id"] is not None:
                await conn.execute(_RUN_USES, ctx.user_id, row["run_id"], [*gpus], name)
        return row is not None

    @tenant_query
    async def tell(
        self,
        ctx: TenantContext,
        ids: Collection[UUID],
        now: datetime,
        *,
        wake: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> list[UUID]:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            rows = await conn.fetch(_TELL, ctx.user_id, list(ids), now, wake)
        return [row["id"] for row in rows]

    @tenant_query
    async def checked(
        self, ctx: TenantContext, command_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            return await conn.fetchval(_CHECKED, ctx.user_id, command_id, now) is not None

    @tenant_query
    async def wakes(
        self, ctx: TenantContext, bot_id: UUID, since: datetime, *, work: UnitOfWork | None = None
    ) -> int:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if work is not None:
                await conn.execute(_WAKE_LOCK, f"{ctx.user_id}:{bot_id}")
            return cast(int, await conn.fetchval(_WAKES, ctx.user_id, bot_id, since))
