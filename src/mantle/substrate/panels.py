"""Tenant-owned dashboard projections. Do not select secrets, tool input or message bodies."""

from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .bots_protocol import BotNotFound, bot_event
from .database import Database
from .events import PostgresEventLog
from .panels_protocol import (
    PanelApproval,
    PanelDevice,
    PanelItem,
    PanelLayout,
    PanelLimit,
    PanelQuestion,
    PanelTask,
    PanelTrigger,
    PanelUpdate,
    PanelUsage,
    Sidebar,
    StaleLayout,
)
from .registry import tenant_query

_BOT = """
    SELECT sidebar,scope_id,projects,home_device,allowed_devices
    FROM public.bots WHERE owner_id=$1 AND id=$2 FOR SHARE
"""
_TASKS = """
    WITH cards AS MATERIALIZED (
    SELECT t.*,s.ordering,r.id AS run_id,r.started_at,d.name AS device
    FROM (VALUES ('waiting',1),('running',2),('queued',3),('paused',4),
                 ('failed',5),('done',6),('cancelled',7)) AS s(state,ordering)
    CROSS JOIN LATERAL (
        SELECT id,bot_id,conversation_id,title,status,waiting_on,waiting_reason,progress,version,updated_at
        FROM public.tasks WHERE owner_id=$1 AND bot_id=$2 AND status=s.state
        ORDER BY updated_at DESC,id LIMIT 6
    ) t
    LEFT JOIN LATERAL (
        SELECT id,device_id,started_at FROM public.runs WHERE owner_id=$1 AND task_id=t.id
        ORDER BY attempt DESC LIMIT 1
    ) r ON true
    LEFT JOIN public.devices d ON d.owner_id=$1 AND d.id=r.device_id AND d.revoked_at IS NULL
    ), models AS MATERIALIZED (
        SELECT DISTINCT ON (u.run_id) u.run_id,u.model
        FROM public.usage_records u
        WHERE u.owner_id=$1 AND u.bot_id=$2
          AND u.ts >= (SELECT min(started_at) FROM cards)
          AND u.run_id=ANY(ARRAY(SELECT run_id FROM cards WHERE run_id IS NOT NULL))
        ORDER BY u.run_id,u.ts DESC,u.id DESC
    )
    SELECT t.id,t.bot_id,t.conversation_id,t.title,t.status,t.waiting_on,t.waiting_reason,
           jsonb_strip_nulls(jsonb_build_object('percent',t.progress->'percent',
                                                'stage',t.progress->'stage')) AS progress,
           t.version,t.device,m.model
    FROM cards t LEFT JOIN models m ON m.run_id=t.run_id
    ORDER BY LEAST(t.ordering,5),t.updated_at DESC,t.id
"""
_TRIGGERS = """
    SELECT id,name,kind,enabled,next_fire_at,last_fired_at,last_result,version
    FROM public.triggers WHERE owner_id=$1 AND bot_id=$2 AND deleted_at IS NULL
    ORDER BY enabled DESC,next_fire_at NULLS LAST,updated_at DESC,id LIMIT 12
"""
_QUESTIONS = """
    SELECT m.id,m.conversation_id,m.content->0->>'prompt' AS prompt,
           m.content->0->'options' AS options
    FROM public.messages m JOIN public.conversations c
      ON c.owner_id=m.owner_id AND c.id=m.conversation_id
    JOIN public.messages original ON original.id=m.reply_to
      AND original.owner_id=m.owner_id AND original.conversation_id=m.conversation_id
      AND original.author_kind='user' AND original.status='complete'
    WHERE m.owner_id=$1 AND m.author_kind='bot' AND m.author_id=$2
      AND c.archived_at IS NULL AND $2=ANY(c.bot_ids)
      AND m.status='complete' AND m.provenance->>'routing'='ask'
      AND m.content->0->>'type'='choice' AND m.content->0->>'answered' IS NULL
    ORDER BY m.created_at DESC,m.id LIMIT 8
"""
_APPROVALS = """
    SELECT id,op,task_id FROM public.approvals
    WHERE owner_id=$1 AND bot_id=$2 AND status='pending'
      AND (expires_at IS NULL OR expires_at>$3) ORDER BY created_at,id LIMIT 8
"""
_RECORDS = """
    SELECT id,scope_id,type AS kind,title,updated_at FROM public.records
    WHERE owner_id=$1 AND scope_id=ANY($2::text[]) AND ($3::text IS NULL OR type=$3)
    ORDER BY updated_at DESC,id LIMIT 8
"""
_FILES = """
    SELECT id,scope_id,kind,name AS title,updated_at FROM public.library_items
    WHERE owner_id=$1 AND scope_id=ANY($2::text[]) AND deleted_at IS NULL
      AND kind='file' ORDER BY updated_at DESC,id LIMIT 8
"""
_DEVICES = """
    SELECT id,name,(status='online' AND cert_expires_at>$3) AS online
    FROM public.devices WHERE owner_id=$1 AND id=ANY($2::uuid[]) AND revoked_at IS NULL
    ORDER BY online DESC,name,id LIMIT 16
"""
_USAGE = """
    SELECT count(*) AS requests,COALESCE(sum(input_tokens+output_tokens),0)::bigint AS tokens
    FROM public.usage_records WHERE owner_id=$1 AND bot_id=$2 AND ts>=$3 AND ts<$4
"""
_LIMITS = """
    SELECT period,amount::text AS amount,unit FROM public.usage_limits
    WHERE owner_id=$1 AND target->>'bot'=$2 ORDER BY period,unit,id LIMIT 8
"""


class PostgresPanelStore:
    def __init__(self, db: Database, events: PostgresEventLog):
        self.db = db
        self.events = events

    @tenant_query
    async def read(
        self, ctx: TenantContext, bot_id: UUID, now: datetime, *, files: bool
    ) -> Sidebar:
        owner = ctx.user_id
        async with self.db.tenant_transaction(ctx) as conn:
            bot = await conn.fetchrow(_BOT, owner, bot_id)
            if bot is None:
                raise BotNotFound
            layout = PanelLayout.stored(bot["sidebar"])
            scopes = [bot["scope_id"], *bot["projects"]]
            items: dict[str, tuple[PanelItem, ...]] = {}
            for panel in layout.panels:
                if panel.config.visible and panel.panel in ("records", "custom"):
                    rows = await conn.fetch(_RECORDS, owner, scopes, panel.config.record_type)
                    items[panel.panel] = tuple(PanelItem(**dict(row)) for row in rows)
            usage = None
            if layout.active("usage"):
                totals = await conn.fetchrow(_USAGE, owner, bot_id, now - timedelta(hours=24), now)
                assert totals is not None
                limits = await conn.fetch(_LIMITS, owner, str(bot_id))
                usage = PanelUsage(
                    **dict(totals), limits=tuple(PanelLimit(**dict(row)) for row in limits)
                )
            devices = [*bot["allowed_devices"]]
            if bot["home_device"]:
                devices.append(bot["home_device"])
            return Sidebar(
                bot_id=bot_id,
                layout=layout,
                revision_id=layout.revision,
                tasks=tuple(PanelTask(**dict(r)) for r in await conn.fetch(_TASKS, owner, bot_id))
                if layout.active("tasks")
                else (),
                triggers=tuple(
                    PanelTrigger(**dict(r)) for r in await conn.fetch(_TRIGGERS, owner, bot_id)
                )
                if layout.active("triggers")
                else (),
                questions=tuple(
                    PanelQuestion(**dict(r)) for r in await conn.fetch(_QUESTIONS, owner, bot_id)
                )
                if layout.active("questions")
                else (),
                approvals=tuple(
                    PanelApproval(**dict(r))
                    for r in await conn.fetch(_APPROVALS, owner, bot_id, now)
                )
                if layout.active("questions")
                else (),
                devices=tuple(
                    PanelDevice(**dict(r)) for r in await conn.fetch(_DEVICES, owner, devices, now)
                )
                if layout.active("devices")
                else (),
                files=tuple(PanelItem(**dict(r)) for r in await conn.fetch(_FILES, owner, scopes))
                if files and layout.active("files")
                else (),
                usage=usage,
                records=items.get("records", ()),
                custom=items.get("custom", ()),
            )

    @tenant_query
    async def configure(self, ctx: TenantContext, bot_id: UUID, change: PanelUpdate) -> PanelLayout:
        async with self.db.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self.db, ctx)
            current = await conn.fetchval(
                "SELECT sidebar FROM public.bots WHERE owner_id=$1 AND id=$2 FOR NO KEY UPDATE",
                ctx.user_id,
                bot_id,
            )
            if current is None:
                raise BotNotFound
            if PanelLayout.stored(current).revision != change.revision_id:
                raise StaleLayout
            layout = PanelLayout(panels=change.panels)
            await conn.execute(
                "UPDATE public.bots SET sidebar=$3 WHERE owner_id=$1 AND id=$2",
                ctx.user_id,
                bot_id,
                layout.model_dump(mode="json")["panels"],
            )
            await self.events.append(ctx, bot_event(ctx, bot_id, "bot.updated"), uow=unit)
            return layout
