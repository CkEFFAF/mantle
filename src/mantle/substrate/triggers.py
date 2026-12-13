"""RLS-scoped trigger definitions and durable firing receipts."""

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .auth import lock_active_owner
from .database import Database
from .events import PostgresEventLog, _event
from .events_protocol import Event
from .inbox_delivery import schedule_notice
from .protocol import UnitOfWork
from .registry import tenant_query
from .sealed_json import Unavailable, seal, unseal
from .triggers_protocol import Fire, Trigger, TriggerConflict, TriggerMissing, trigger_event

_FIELDS = """id,bot_id,name,kind,spec,task_template,enabled,next_fire_at,created_at,updated_at,
   armed_at,version,fire_count,failure_streak,last_fired_at,last_result,webhook_secret_hash,hook_hits,deleted_at"""
_GET = f"SELECT {_FIELDS} FROM public.triggers WHERE id=$1 AND deleted_at IS NULL"
_LOCK = f"SELECT {_FIELDS} FROM public.triggers WHERE id=$1 AND deleted_at IS NULL FOR UPDATE"
_LIST = f"""
    SELECT {_FIELDS} FROM public.triggers WHERE deleted_at IS NULL
    AND ($1::uuid IS NULL OR bot_id=$1)
    AND ($2::text IS NULL OR (enabled AND kind='event' AND spec->>'event_type'=$2))
    AND ($3::uuid IS NULL OR id>$3) ORDER BY id LIMIT $4
"""
_RECEIPT = "trigger_id,dedupe_key,fired_at,task_id,outcome,generation"
_HISTORY = f"""SELECT {_RECEIPT} FROM public.trigger_fires
 WHERE trigger_id=$1 ORDER BY fired_at DESC,dedupe_key LIMIT $2"""
_PREVIOUS = f"SELECT {_RECEIPT} FROM public.trigger_fires WHERE trigger_id=$1 AND dedupe_key=$2"
_RECEIVED = f"SELECT {_RECEIPT} FROM public.trigger_fires WHERE task_id=$1"


def _trigger(row: asyncpg.Record) -> Trigger:
    data = dict(row)
    data["hook_hits"] = tuple(data["hook_hits"])
    return Trigger(**data)


def _aad(ctx: TenantContext, task_id: UUID) -> bytes:
    return b"mantle:trigger-context:v1:" + ctx.user_id.bytes + task_id.bytes


class PostgresTriggerStore:
    def __init__(self, db: Database, events: PostgresEventLog) -> None:
        self.db = db
        self.events = events

    def unit(
        self, ctx: TenantContext, work: UnitOfWork | None = None
    ) -> AbstractAsyncContextManager[UnitOfWork]:
        return self.db.unit_of_work(ctx, work)

    @tenant_query
    async def create(self, ctx: TenantContext, item: Trigger, work: UnitOfWork) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            await conn.execute(
                """
              INSERT INTO public.triggers
                (id,owner_kind,owner_id,bot_id,name,kind,spec,task_template,enabled,next_fire_at,
                 created_at,armed_at,updated_at,webhook_secret_hash)
              VALUES ($1,'user',$2,$3,$4,$5,$6,$7,$8,$9,$10,$10,$10,$11)
            """,
                item.id,
                ctx.user_id,
                item.bot_id,
                item.name,
                item.kind,
                item.spec,
                item.task_template,
                item.enabled,
                item.next_fire_at,
                item.created_at,
                item.webhook_secret_hash,
            )
            await self.events.append(ctx, trigger_event(ctx, item, "trigger.created"), uow=unit)

    @tenant_query
    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Trigger | None:
        async with self.db.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self.db, ctx).fetchrow(
                _GET if work is None else _LOCK, key
            )
        return _trigger(row) if row else None

    @tenant_query
    async def list_triggers(
        self,
        ctx: TenantContext,
        *,
        bot: UUID | None = None,
        event_type: str | None = None,
        after: UUID | None = None,
        limit: int = 100,
    ) -> list[Trigger]:
        async with self.db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, bot, event_type, after, max(1, min(limit, 200)))
        return [_trigger(r) for r in rows]

    @tenant_query
    async def save(
        self,
        ctx: TenantContext,
        item: Trigger,
        work: UnitOfWork,
        *,
        event: str | None = None,
        fire: Fire | None = None,
        notify: bool = False,
    ) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            if not await conn.fetchval(
                """
                UPDATE public.triggers SET name=$2,spec=$3,task_template=$4,enabled=$5,
                  next_fire_at=$6,updated_at=$7,armed_at=$8,version=$9,fire_count=$10,
                  failure_streak=$11,last_fired_at=$12,last_result=$13,hook_hits=$14,
                  deleted_at=$15,webhook_secret_hash=$16,
                  retry_at=CASE WHEN next_fire_at IS NOT DISTINCT FROM $6 THEN retry_at END
                WHERE id=$1 AND deleted_at IS NULL RETURNING id
            """,
                item.id,
                item.name,
                item.spec,
                item.task_template,
                item.enabled,
                item.next_fire_at,
                item.updated_at,
                item.armed_at,
                item.version,
                item.fire_count,
                item.failure_streak,
                item.last_fired_at,
                item.last_result,
                list(item.hook_hits),
                item.deleted_at,
                item.webhook_secret_hash,
            ):
                raise TriggerMissing
            if event:
                await self.events.append(ctx, trigger_event(ctx, item, event, fire), uow=unit)
            if notify:
                disabled = await self.events.append(
                    ctx, trigger_event(ctx, item, "trigger.disabled"), uow=unit
                )
                await schedule_notice(
                    self.db, unit, item.updated_at, "trigger", item.id, disabled.id
                )

    @tenant_query
    async def history(self, ctx: TenantContext, key: UUID, limit: int = 50) -> list[Fire]:
        async with self.db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_HISTORY, key, max(1, min(limit, 200)))
        return [Fire(**dict(row)) for row in rows]

    @tenant_query
    async def previous(
        self, ctx: TenantContext, key: UUID, token: str, work: UnitOfWork
    ) -> Fire | None:
        async with self.db.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self.db, ctx).fetchrow(_PREVIOUS, key, token)
        return Fire(**dict(row)) if row else None

    @tenant_query
    async def receipt(self, ctx: TenantContext, task_id: UUID) -> Fire | None:
        async with self.db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_RECEIVED, task_id)
        return Fire(**dict(row)) if row else None

    @tenant_query
    async def record(
        self, ctx: TenantContext, fire: Fire, context: JsonObject | None, work: UnitOfWork
    ) -> None:
        private = None
        if context is not None and fire.task_id:
            private = seal(self.db.action_keys, context, _aad(ctx, fire.task_id), 65536)
            if private is None:
                raise Unavailable
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            if not await conn.fetchval(
                """
                INSERT INTO public.trigger_fires
                  (owner_kind,owner_id,trigger_id,dedupe_key,fired_at,task_id,outcome,generation,context)
                VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8)
                ON CONFLICT(owner_id,trigger_id,dedupe_key) DO NOTHING RETURNING trigger_id
            """,
                ctx.user_id,
                fire.trigger_id,
                fire.dedupe_key,
                fire.fired_at,
                fire.task_id,
                fire.outcome,
                fire.generation,
                private,
            ):
                raise TriggerConflict

    @tenant_query
    async def complete(self, ctx: TenantContext, fire: Fire, work: UnitOfWork) -> bool:
        async with self.db.unit_of_work(ctx, work) as unit:
            return bool(
                await unit.connection_for(self.db, ctx).fetchval(
                    """
               UPDATE public.trigger_fires SET outcome=$4 WHERE trigger_id=$1 AND dedupe_key=$2
                  AND task_id=$3 AND outcome='queued' RETURNING trigger_id
            """,
                    fire.trigger_id,
                    fire.dedupe_key,
                    fire.task_id,
                    fire.outcome,
                )
            )

    @tenant_query
    async def input_for(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        async with self.db.tenant_transaction(ctx) as conn:
            private = await conn.fetchval(
                "SELECT context FROM public.trigger_fires WHERE task_id=$1", task_id
            )
        return (
            unseal(self.db.action_keys, private, _aad(ctx, task_id))
            if private is not None
            else None
        )

    @tenant_query
    async def owner_active(self, ctx: TenantContext, work: UnitOfWork) -> bool:
        async with self.db.unit_of_work(ctx, work) as unit:
            return await lock_active_owner(unit.connection_for(self.db, ctx), ctx.user_id)

    @tenant_query
    async def window_ready(
        self, ctx: TenantContext, key: UUID, slot: datetime, now: datetime, work: UnitOfWork
    ) -> bool:
        # Capture a fixed upper bound on transactions already writing at the first
        # observation. Don't hold row locks waiting for them or chase newer writers.
        async with self.db.unit_of_work(ctx, work) as unit:
            return bool(
                await unit.connection_for(self.db, ctx).fetchval(
                    """
              WITH fence AS (
                SELECT CASE WHEN observation_slot=$2 THEN observation_xid
                            ELSE pg_current_xact_id() END AS cutoff
                FROM public.triggers WHERE id=$1 AND deleted_at IS NULL
              ), state AS (
                SELECT cutoff, admin.event_watermark() >= cutoff AS ready FROM fence
              )
              UPDATE public.triggers t SET observation_slot=$2, observation_xid=state.cutoff,
                retry_at=CASE WHEN NOT state.ready THEN $3::timestamptz + interval '150 ms' END
              FROM state WHERE t.id=$1 RETURNING state.ready
            """,
                    key,
                    slot,
                    now,
                )
            )

    @tenant_query
    async def window(
        self,
        ctx: TenantContext,
        kind: str,
        start: datetime,
        end: datetime,
        after: int,
        work: UnitOfWork,
    ) -> list[Event]:
        async with self.db.unit_of_work(ctx, work) as unit:
            rows = await unit.connection_for(self.db, ctx).fetch(
                """
                SELECT id,ts,owner_kind,owner_id,scope_id,type,actor,payload,trust,request_id,provenance
                FROM public.events WHERE owner_kind='user' AND owner_id=$1 AND type=$2
                AND ts>=$3 AND ts<$4 AND id>$5 ORDER BY id LIMIT 200
            """,
                ctx.user_id,
                kind,
                start,
                end,
                after,
            )
        return [_event(row) for row in rows]
