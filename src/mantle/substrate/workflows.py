"""RLS-protected workflow ledgers. All effects and the next wake share one commit."""

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .auth import lock_active_owner
from .database import Database
from .device_access import _APPROVAL, _approval, record_approval
from .events import PostgresEventLog
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .protocol import UnitOfWork
from .registry import tenant_query
from .sealed_json import Unavailable, seal, unseal
from .workflows_protocol import (
    Step,
    Workflow,
    WorkflowConflict,
    WorkflowMissing,
    WorkflowRun,
    wake,
    workflow_event,
)

_DEFINITION = "id,name,version,graph,source,enabled,created_at,updated_at,deleted_at"
_GET = f"SELECT {_DEFINITION} FROM public.workflows WHERE id=$1 AND deleted_at IS NULL"
_LOCK = f"SELECT {_DEFINITION} FROM public.workflows WHERE id=$1 AND deleted_at IS NULL FOR UPDATE"
_LIST = f"""SELECT {_DEFINITION} FROM public.workflows WHERE deleted_at IS NULL
    AND ($1::uuid IS NULL OR id>$1) ORDER BY id LIMIT $2"""
_RUN = """id,workflow_id,workflow_version,graph,inputs,variables,status,revision,
         active_nodes,stop,started_at,ended_at,wake_at,max_tokens,spent_tokens,budget_blocked"""
_READ_RUN = f"SELECT {_RUN} FROM public.workflow_runs WHERE id=$1 FOR SHARE"
_LOCK_RUN = f"SELECT {_RUN} FROM public.workflow_runs WHERE id=$1 FOR UPDATE"
_REVIEW = f"""
    INSERT INTO public.approvals(id,owner_kind,owner_id,bot_id,workflow_run_id,op,op_class,path,
       created_at,action,summary,expires_at)
    VALUES($1,'user',$2,$3,$4,'workflow.approve','permission',$5,$6,$7,$8,$9)
    RETURNING {_APPROVAL}
"""
_CLOSE = f"""UPDATE public.approvals SET status=$3,decided_at=$4,decided_via='rule'
           WHERE id=$1 AND workflow_run_id=$2 AND status='pending'
           AND ($3='cancelled' OR expires_at<=$4)
           RETURNING {_APPROVAL}"""


def _aad(ctx: TenantContext, key: UUID, label: str) -> bytes:
    return b"mantle:workflow:v1:" + ctx.user_id.bytes + key.bytes + label.encode()


class PostgresWorkflowStore:
    def __init__(self, db: Database, events: PostgresEventLog) -> None:
        self.db = db
        self.events = events

    def unit(
        self, ctx: TenantContext, work: UnitOfWork | None = None
    ) -> AbstractAsyncContextManager[UnitOfWork]:
        return self.db.unit_of_work(ctx, work)

    def _seal(self, ctx: TenantContext, key: UUID, label: str, data: JsonObject) -> JsonObject:
        private = seal(self.db.action_keys, data, _aad(ctx, key, label), 1024 * 1024)
        if private is None:
            raise Unavailable
        return private

    def _open(self, ctx: TenantContext, key: UUID, label: str, data: JsonObject) -> JsonObject:
        return unseal(self.db.action_keys, data, _aad(ctx, key, label))

    def _definition(self, ctx: TenantContext, row: asyncpg.Record) -> Workflow:
        data = dict(row)
        data["graph"] = self._open(ctx, row["id"], "definition", row["graph"])
        return Workflow(**data)

    @tenant_query
    async def define(self, ctx: TenantContext, item: Workflow, work: UnitOfWork) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            private = self._seal(ctx, item.id, "definition", item.graph)
            if item.version == 1:
                kind = "workflow.created"
                saved = await conn.fetchval(
                    """
                    INSERT INTO public.workflows(owner_kind,owner_id,id,name,version,graph,source,enabled,created_at,updated_at)
                    VALUES('user',$1,$2,$3,1,$4,$5,$6,$7,$7) ON CONFLICT DO NOTHING RETURNING id
                """,
                    ctx.user_id,
                    item.id,
                    item.name,
                    private,
                    item.source,
                    item.enabled,
                    item.created_at,
                )
            else:
                kind = "workflow.deleted" if item.deleted_at else "workflow.updated"
                saved = await conn.fetchval(
                    """
                   UPDATE public.workflows SET name=$2,version=$3,graph=$4,enabled=$5,updated_at=$6,deleted_at=$7
                   WHERE id=$1 AND version=$3::int-1 AND deleted_at IS NULL RETURNING id
                """,
                    item.id,
                    item.name,
                    item.version,
                    private,
                    item.enabled,
                    item.updated_at,
                    item.deleted_at,
                )
            if saved is None:
                raise WorkflowConflict
            await self.events.append(ctx, workflow_event(ctx, item.id, kind), uow=unit)

    @tenant_query
    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Workflow | None:
        async with self.db.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self.db, ctx).fetchrow(_LOCK if work else _GET, key)
            return self._definition(ctx, row) if row else None

    @tenant_query
    async def definitions(
        self, ctx: TenantContext, after: UUID | None = None, limit: int = 100
    ) -> list[Workflow]:
        async with self.db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, after, min(200, max(1, limit)))
        return [self._definition(ctx, row) for row in rows]

    @tenant_query
    async def run(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> WorkflowRun | None:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await conn.fetchrow(_LOCK_RUN if work else _READ_RUN, key)
            if not row:
                return None
            rows = await conn.fetch(
                """
                SELECT id,node_id,attempt,ordinal,kind,status,output,task_id,approval_id,
                  wake_at,started_at,ended_at FROM public.workflow_steps
                WHERE workflow_run_id=$1 ORDER BY ordinal
            """,
                key,
            )
        fields = dict(row)
        for name in ("graph", "inputs", "variables"):
            fields[name] = self._open(ctx, key, name, fields[name])
        fields["active_nodes"] = tuple(fields["active_nodes"])
        steps = []
        for record in rows:
            values = dict(record)
            values["output"] = self._open(ctx, record["id"], "output", record["output"])
            steps.append(Step(**values))
        return WorkflowRun(**fields, steps=tuple(steps))

    @tenant_query
    async def persist(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        changed: list[Step],
        now: datetime,
        work: UnitOfWork,
    ) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            private = self._seal(ctx, run.id, "variables", run.variables)
            if run.revision == 1:
                await conn.execute(
                    """
                  INSERT INTO public.workflow_runs(owner_kind,owner_id,id,workflow_id,workflow_version,
                    graph,inputs,variables,status,revision,active_nodes,stop,started_at,wake_at,max_tokens)
                  VALUES('user',$1,$2,$3,$4,$5,$6,$7,'running',1,$8,'{}',$9,$9,$10)
                """,
                    ctx.user_id,
                    run.id,
                    run.workflow_id,
                    run.workflow_version,
                    self._seal(ctx, run.id, "graph", run.graph),
                    self._seal(ctx, run.id, "inputs", run.inputs),
                    private,
                    list(run.active_nodes),
                    now,
                    run.max_tokens,
                )
                await self.events.append(
                    ctx, workflow_event(ctx, run.workflow_id, "workflow.run_started", run), uow=unit
                )
            elif not await conn.fetchval(
                """
                UPDATE public.workflow_runs SET status=$2,revision=$3,variables=$4,active_nodes=$5,
                     stop=$6,ended_at=$7,wake_at=$8
                WHERE id=$1 AND revision=$3::bigint-1 AND ended_at IS NULL RETURNING id
            """,
                run.id,
                run.status,
                run.revision,
                private,
                list(run.active_nodes),
                run.stop,
                run.ended_at,
                run.wake_at,
            ):
                raise WorkflowConflict
            for step in changed:
                saved = await conn.fetchval(
                    """
                    INSERT INTO public.workflow_steps AS s(owner_kind,owner_id,id,workflow_run_id,node_id,
                        attempt,ordinal,kind,status,input,output,task_id,approval_id,wake_at,started_at,ended_at)
                    VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
                    ON CONFLICT(owner_id,workflow_run_id,node_id,attempt) DO UPDATE SET
                        status=EXCLUDED.status,output=EXCLUDED.output,wake_at=EXCLUDED.wake_at,ended_at=EXCLUDED.ended_at
                    WHERE s.id=EXCLUDED.id AND s.status='waiting' RETURNING s.id
                """,
                    ctx.user_id,
                    step.id,
                    run.id,
                    step.node_id,
                    step.attempt,
                    step.ordinal,
                    step.kind,
                    step.status,
                    self._seal(ctx, step.id, "input", step.input),
                    self._seal(ctx, step.id, "output", step.output),
                    step.task_id,
                    step.approval_id,
                    step.wake_at,
                    step.started_at,
                    step.ended_at,
                )
                if not saved:
                    raise WorkflowConflict
                event = await self.events.append(
                    ctx,
                    workflow_event(ctx, run.workflow_id, "workflow.step_changed", run, step),
                    uow=unit,
                )
                if step.kind == "notify" and step.status == "done":
                    await schedule_notice(self.db, unit, now, "workflow", step.id, event.id)
            if run.ended_at:
                await self.events.append(
                    ctx, workflow_event(ctx, run.workflow_id, "workflow.run_ended", run), uow=unit
                )
            elif run.wake_at:
                await PostgresJobQueue(self.db).enqueue(wake(ctx, run), now, work=unit)

    @tenant_query
    async def active(self, ctx: TenantContext, work: UnitOfWork) -> bool:
        async with self.db.unit_of_work(ctx, work) as unit:
            return await lock_active_owner(unit.connection_for(self.db, ctx), ctx.user_id)

    @tenant_query
    async def read(self, ctx: TenantContext, key: UUID, name: str, work: UnitOfWork) -> JsonValue:
        async with self.db.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self.db, ctx).fetchrow(
                """
              SELECT body -> $3::text AS value FROM public.records
              WHERE owner_kind='user' AND owner_id=$1 AND id=$2 AND body ? $3
            """,
                ctx.user_id,
                key,
                name,
            )
        if not row:
            raise WorkflowMissing
        value: JsonValue = row["value"]
        return value

    @tenant_query
    async def review(
        self,
        ctx: TenantContext,
        key: UUID,
        run_id: UUID,
        bot_id: UUID,
        node: str,
        summary: str,
        expires: datetime,
        now: datetime,
        work: UnitOfWork,
    ) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            action = {
                "operation": "workflow.approve",
                "workflow_run_id": str(run_id),
                "node_id": node,
            }
            row = await unit.connection_for(self.db, ctx).fetchrow(
                _REVIEW,
                key,
                ctx.user_id,
                bot_id,
                run_id,
                f"workflow:{run_id}:{node}",
                now,
                action,
                summary,
                expires,
            )
            assert row
            await record_approval(self.db, self.events, ctx, unit, _approval(row), now)

    @tenant_query
    async def decision(
        self,
        ctx: TenantContext,
        key: UUID,
        run_id: UUID,
        now: datetime,
        work: UnitOfWork,
        *,
        cancel: bool = False,
    ) -> str:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await conn.fetchrow(
                _CLOSE, key, run_id, "cancelled" if cancel else "expired", now
            )
            if row:
                await record_approval(self.db, self.events, ctx, unit, _approval(row), now)
                return str(row["status"])
            result = await conn.fetchval(
                "SELECT status FROM public.approvals WHERE id=$1 AND workflow_run_id=$2",
                key,
                run_id,
            )
            return str(result or "missing")

    @tenant_query
    async def input_for(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        async with self.db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                "SELECT id,input FROM public.workflow_steps WHERE task_id=$1 AND kind='task'",
                task_id,
            )
            return self._open(ctx, row["id"], "input", row["input"]) if row else None

    @tenant_query
    async def notice(self, ctx: TenantContext, key: UUID) -> str | None:
        async with self.db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                "SELECT input FROM public.workflow_steps WHERE id=$1 AND kind='notify' AND status='done'",
                key,
            )
            return str(self._open(ctx, key, "input", row["input"])["text"]) if row else None
