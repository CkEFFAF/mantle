"""PostgreSQL folder grants and approvals."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.clock import SystemClock
from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .bots import PostgresBotStore
from .bots_protocol import BotChanges
from .database import Database, DatabaseUnitOfWork
from .device_access_protocol import (
    AGENT_PERMISSION,
    APPLY_APPROVAL,
    EXPIRE_APPROVAL,
    AccessNotFound,
    Approval,
    ApprovalDraft,
    ApprovalStatus,
    ApprovalUse,
    FolderGrant,
    OpClass,
    Review,
    covers,
    device_root,
    filesystem,
)
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .protocol import Owner, UnitOfWork
from .registry import tenant_query
from .sealed_json import Unavailable, seal, unseal
from .tasks_protocol import Run

_GRANT = "id, device_id, root, op_class, bot_id, uses_left, created_at, approval_id"
_APPROVAL = """id, device_id, bot_id, task_id, run_id, op, op_class, path, detail, status,
      remember, message_id, created_at, decided_at, action, summary, estimate, tainted_by,
      expires_at, decided_via, consumed_at"""
_GRANTS = f"SELECT {_GRANT} FROM public.device_folder_grants WHERE device_id = $1 ORDER BY root, id"
_ADD = f"""
    INSERT INTO public.device_folder_grants
      (id, owner_kind, owner_id, device_id, root, op_class, bot_id, uses_left, created_at,
       approval_id)
    VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9)
    RETURNING {_GRANT}
"""
_REVOKE = "DELETE FROM public.device_folder_grants WHERE id = $1 RETURNING id"
_CANDIDATES = f"""
    SELECT {_GRANT} FROM public.device_folder_grants AS g
    WHERE device_id = $1 AND op_class = $2 AND (bot_id IS NULL OR bot_id = $3)
      AND (uses_left IS NULL OR uses_left > 0)
      AND (NOT $8::boolean OR approval_id IS NOT NULL)
      AND (approval_id IS NULL OR EXISTS (
        SELECT 1 FROM public.approvals AS a
        WHERE a.id = g.approval_id AND a.task_id = $4 AND a.op = $5 AND a.path = $6
          AND a.detail->>'fingerprint' = $7 AND a.status = 'approved'
          AND ((a.action IS NULL AND NOT $8)
               OR (a.run_id = $9 AND a.expires_at > $10 AND a.action IS NOT NULL))
      ))
    ORDER BY uses_left IS NOT NULL, created_at
    FOR UPDATE
"""
_TRUSTED = """
    SELECT 1 FROM public.bots AS b JOIN public.devices AS d ON d.owner_id = b.owner_id
    WHERE b.id = $1 AND d.id = $2 AND b.status = 'active'
      AND b.permission_mode->>'preset' = 'full_trust'
"""
_SPEND = """
    UPDATE public.device_folder_grants SET uses_left = uses_left - 1
    WHERE id = $1 AND uses_left > 0
"""
_SPENT = "DELETE FROM public.device_folder_grants WHERE id = $1 AND uses_left = 0"
_LOCK_RUN = """
    SELECT id FROM public.runs WHERE id=$1 AND task_id=$2 AND bot_id=$3
      AND status='running' AND lease_epoch=$4
      AND (lease_expires_at IS NULL OR lease_expires_at > $5) FOR SHARE
"""
_REQUEST = f"""
    INSERT INTO public.approvals
      (id, owner_kind, owner_id, device_id, bot_id, task_id, run_id, op, op_class, path, detail,
       created_at, action, summary, estimate, tainted_by, expires_at, invocation)
    VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17)
    RETURNING {_APPROVAL}
"""
_ATTACH = "UPDATE public.approvals SET message_id = $2 WHERE id = $1"
_LIST = f"""
    SELECT {_APPROVAL} FROM public.approvals
    WHERE ($1::text IS NULL OR status = $1)
    ORDER BY created_at DESC, id DESC LIMIT $2
"""
_GET = f"SELECT {_APPROVAL} FROM public.approvals WHERE id = $1"
# A chat card can be withdrawn or archived while the classifier runs. Take
# the conversation lock first, matching the message store's redaction order.
_OPEN_CHAT = """
    SELECT id FROM public.conversations WHERE archived_at IS NULL AND id=(
        SELECT conversation_id FROM public.messages WHERE id=$1
    ) FOR SHARE
"""
_OPEN_CARD = """
    SELECT author_id FROM public.messages
    WHERE id=$1 AND conversation_id=$2 AND status='complete' AND author_kind='bot'
      AND provenance->>'approval'=$3 AND content->0->>'type'='choice'
      AND content->0->>'question_id'=$3 AND content->0->>'answered' IS NULL
      AND content->0->'options' @> pg_catalog.jsonb_build_array(
          pg_catalog.jsonb_build_object('id',$4::text))
    FOR SHARE
"""
_LOCK_REPLY = """
    SELECT id FROM public.approvals WHERE id=$1 AND status='pending'
      AND ($2::uuid IS NULL OR (message_id=$2 AND bot_id=$3))
    FOR UPDATE
"""
_DECIDE = f"""
    UPDATE public.approvals SET status = $2, remember = $3, decided_at = $4,
      decided_via = CASE WHEN $5::boolean THEN 'reply' ELSE 'ui' END,
      invocation = CASE WHEN $2 = 'approved' THEN invocation END
    WHERE id = $1 AND status = 'pending' AND (expires_at IS NULL OR expires_at > $4)
      AND (NOT $3 OR (NOT $5 AND op NOT IN ('workflow.approve', 'agent.permission')))
    RETURNING {_APPROVAL}
"""
_AGENT_REQUEST = f"""
    SELECT {_APPROVAL} FROM public.approvals
    WHERE run_id = $1 AND op = 'agent.permission' AND detail->>'request' = $2
    ORDER BY created_at DESC, id DESC LIMIT 1
"""
_CLOSE_AGENT_REQUESTS = f"""
    UPDATE public.approvals SET status = 'cancelled', decided_at = $2, decided_via = 'rule'
    WHERE run_id = $1 AND op = 'agent.permission' AND status = 'pending'
      AND ($3::text IS NULL OR detail->>'request'=$3)
    RETURNING {_APPROVAL}
"""
_EXPIRE = f"""
    UPDATE public.approvals SET status = 'expired', decided_at = $2, decided_via = 'rule', invocation = NULL
    WHERE id = $1 AND status = 'pending' AND expires_at <= $2
    RETURNING {_APPROVAL}
"""
_CANCEL = f"""
    UPDATE public.approvals SET status = 'cancelled', decided_at = $2, decided_via = 'rule', invocation = NULL
    WHERE run_id = $1 AND status = 'pending' AND action IS NOT NULL
    RETURNING {_APPROVAL}
"""
_WITHDRAW = f"""
    UPDATE public.approvals SET status = 'cancelled', decided_at = $2, decided_via = 'rule', invocation = NULL
    WHERE id = $1 AND status = 'pending'
    RETURNING {_APPROVAL}
"""
_TAKE = """
    WITH waiting AS (
        SELECT id, invocation FROM public.approvals WHERE id = $1 AND run_id = $2
          AND task_id = $3 AND bot_id = $4 AND status = 'approved'
          AND expires_at > $5 AND invocation IS NOT NULL AND consumed_at IS NULL FOR UPDATE
    )
    UPDATE public.approvals a SET invocation = NULL FROM waiting w
    WHERE a.id = w.id RETURNING w.invocation
"""
_DISCARD = """
    UPDATE public.approvals SET invocation = NULL
    WHERE run_id = $1 AND action IS NOT NULL AND invocation IS NOT NULL
"""
_CONSUME = """
    UPDATE public.approvals SET consumed_at = $5
    WHERE id = (SELECT id FROM public.approvals
        WHERE bot_id = $1 AND task_id = $2 AND run_id = $3 AND op_class = 'permission'
          AND status = 'approved' AND detail->>'fingerprint' = $4
          AND consumed_at IS NULL AND expires_at > $5
        ORDER BY created_at DESC, id DESC LIMIT 1 FOR UPDATE)
      AND consumed_at IS NULL
    RETURNING id
"""


def _grant(row: asyncpg.Record) -> FolderGrant:
    return FolderGrant(
        row["id"],
        row["device_id"],
        row["root"],
        row["op_class"],
        row["bot_id"],
        row["uses_left"],
        row["created_at"],
        row["approval_id"],
    )


def _approval(row: asyncpg.Record) -> Approval:
    detail = row["detail"]
    return Approval(
        id=row["id"],
        device_id=row["device_id"],
        bot_id=row["bot_id"],
        task_id=row["task_id"],
        run_id=row["run_id"],
        op=row["op"],
        op_class=row["op_class"],
        path=row["path"],
        detail=cast(JsonObject, json.loads(detail) if isinstance(detail, str) else detail),
        status=row["status"],
        remember=row["remember"],
        message_id=row["message_id"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
        decided_via=row["decided_via"],
        consumed_at=row["consumed_at"],
        review=Review(
            row["action"],
            row["summary"],
            row["expires_at"],
            tuple(row["tainted_by"]),
            row["estimate"],
        )
        if row["action"] is not None
        else None,
    )


def _aad(ctx: TenantContext, run_id: UUID, approval_id: UUID) -> bytes:
    return b"mantle:approval:v1:" + ctx.user_id.bytes + run_id.bytes + approval_id.bytes


class PostgresDeviceAccessStore:
    def __init__(self, database: Database, clock: Clock | None = None) -> None:
        self._database = database
        self._clock = clock
        self._events = PostgresEventLog(database, clock or SystemClock())

    @tenant_query
    async def grants(self, ctx: TenantContext, device_id: UUID) -> list[FolderGrant]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_grant(row) for row in await conn.fetch(_GRANTS, device_id)]

    @tenant_query
    async def grant(self, ctx: TenantContext, grant: FolderGrant) -> FolderGrant:
        async with self._database.tenant_transaction(ctx) as conn:
            try:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        _ADD,
                        grant.id,
                        ctx.user_id,
                        grant.device_id,
                        grant.root,
                        grant.op_class,
                        grant.bot_id,
                        grant.uses_left,
                        grant.created_at,
                        grant.approval_id,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise AccessNotFound from None
        assert row is not None
        return _grant(row)

    @tenant_query
    async def revoke(self, ctx: TenantContext, grant_id: UUID) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_REVOKE, grant_id) is None:
                raise AccessNotFound

    @tenant_query
    async def use(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op_class: OpClass,
        path: str,
        bot_id: UUID,
        approval: ApprovalUse | None = None,
        *,
        consume: bool = True,
    ) -> str | None:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _CANDIDATES,
                device_id,
                op_class,
                bot_id,
                approval.task_id if approval else None,
                approval.op if approval else None,
                path,
                approval.fingerprint if approval else None,
                approval.explicit if approval else False,
                approval.run_id if approval else None,
                approval.at if approval else None,
            )
            for row in rows:
                found = _grant(row)
                if not covers(found.root, path):
                    continue
                if consume and found.uses_left is not None:
                    await conn.execute(_SPEND, found.id)
                    await conn.execute(_SPENT, found.id)
                return device_root(found.root, path, op_class)
            if not (approval and approval.explicit) and await conn.fetchval(
                _TRUSTED, bot_id, device_id
            ):
                return filesystem(path)
        return None

    @tenant_query
    async def request(self, ctx: TenantContext, draft: ApprovalDraft, now: datetime) -> Approval:
        sealed = None
        if draft.invocation is not None:
            if draft.review is None or draft.run_id is None:
                raise AccessNotFound
            try:
                sealed = seal(
                    self._database.action_keys,
                    draft.invocation,
                    _aad(ctx, draft.run_id, draft.id),
                    768 * 1024 - 256,
                )
            except Unavailable:
                raise AccessNotFound from None
            if sealed is None:
                raise AccessNotFound
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            try:
                async with conn.transaction():
                    if (
                        draft.review is not None
                        and await conn.fetchval(
                            _LOCK_RUN,
                            draft.run_id,
                            draft.task_id,
                            draft.bot_id,
                            draft.detail.get("lease_epoch"),
                            now,
                        )
                        is None
                    ):
                        raise AccessNotFound
                    row = await conn.fetchrow(
                        _REQUEST,
                        draft.id,
                        ctx.user_id,
                        draft.device_id,
                        draft.bot_id,
                        draft.task_id,
                        draft.run_id,
                        draft.op,
                        draft.op_class,
                        draft.path,
                        draft.detail,
                        now,
                        draft.review.action if draft.review else None,
                        draft.review.summary if draft.review else None,
                        draft.review.estimate if draft.review else None,
                        list(draft.review.tainted_by) if draft.review else [],
                        draft.review.expires_at if draft.review else None,
                        sealed,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise AccessNotFound from None
            if row is None:
                raise AccessNotFound
            await record_approval(self._database, self._events, ctx, unit, _approval(row), now)
        assert row is not None
        return _approval(row)

    @tenant_query
    async def attach_message(self, ctx: TenantContext, approval_id: UUID, message_id: UUID) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            await conn.execute(_ATTACH, approval_id, message_id)

    @tenant_query
    async def approvals(
        self, ctx: TenantContext, *, status: ApprovalStatus | None = "pending", limit: int = 50
    ) -> list[Approval]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, status, max(1, min(limit, 200)))
        return [_approval(row) for row in rows]

    @tenant_query
    async def get(self, ctx: TenantContext, approval_id: UUID) -> Approval | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, approval_id)
        return None if row is None else _approval(row)

    @tenant_query
    async def decide(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        approve: bool,
        remember: bool,
        grant_id: UUID,
        now: datetime,
        *,
        via_reply: bool = False,
        reply_message: UUID | None = None,
    ) -> Approval:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            author: UUID | None = None
            if reply_message is not None:
                chat = await conn.fetchval(_OPEN_CHAT, reply_message)
                if not via_reply or chat is None:
                    raise AccessNotFound
                author = await conn.fetchval(
                    _OPEN_CARD, reply_message, chat, str(approval_id), "once" if approve else "deny"
                )
                if author is None:
                    raise AccessNotFound
            if via_reply:
                if not await conn.fetchval(_LOCK_REPLY, approval_id, reply_message, author):
                    raise AccessNotFound
                if self._clock:
                    now = self._clock.now()
            row = await conn.fetchrow(
                _DECIDE, approval_id, "approved" if approve else "denied", remember, now, via_reply
            )
            if row is None:
                raise AccessNotFound
            decided = _approval(row)
            if remember and decided.review is not None:
                if not approve:
                    raise AccessNotFound
                bot = await conn.fetchrow(
                    "SELECT permission_mode, version FROM public.bots WHERE id = $1 FOR UPDATE",
                    decided.bot_id,
                )
                if bot is None or bot["version"] != decided.review.action.get("bot_version"):
                    raise AccessNotFound
                mode = decided.review.remember(bot["permission_mode"])
                await PostgresBotStore(self._database, self._events).update(
                    ctx,
                    decided.bot_id,
                    BotChanges(permission_mode=mode),
                    bot["version"],
                    now,
                    work=unit,
                )
            if approve and decided.device_id is not None and decided.op != AGENT_PERMISSION:
                standing = remember and decided.review is None
                await conn.execute(
                    _ADD,
                    grant_id,
                    ctx.user_id,
                    decided.device_id,
                    decided.path,
                    decided.op_class,
                    decided.bot_id,
                    None if standing else 1,
                    now,
                    None if standing else decided.id,
                )
            await record_approval(self._database, self._events, ctx, unit, decided, now)
        return decided

    @tenant_query
    async def agent_request(
        self, ctx: TenantContext, run_id: UUID, request: str
    ) -> Approval | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_AGENT_REQUEST, run_id, request)
        return None if row is None else _approval(row)

    @tenant_query
    async def close_agent_requests(
        self, ctx: TenantContext, run_id: UUID, now: datetime, *, request: str | None = None
    ) -> list[Approval]:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            closed = [
                _approval(row)
                for row in await conn.fetch(_CLOSE_AGENT_REQUESTS, run_id, now, request)
            ]
            for approval in closed:
                await record_approval(self._database, self._events, ctx, unit, approval, now)
        return closed

    @tenant_query
    async def take_invocation(
        self, ctx: TenantContext, run: Run, approval_id: UUID, now: datetime
    ) -> JsonObject | None:
        async with self._database.tenant_transaction(ctx) as conn:
            if (
                await conn.fetchval(
                    _LOCK_RUN, run.id, run.task_id, run.bot_id, run.lease_epoch, now
                )
                is None
            ):
                return None
            sealed = await conn.fetchval(_TAKE, approval_id, run.id, run.task_id, run.bot_id, now)
            if sealed is None:
                return None
            try:
                return unseal(self._database.action_keys, sealed, _aad(ctx, run.id, approval_id))
            except Unavailable:
                return None

    @tenant_query
    async def consume_review(self, ctx: TenantContext, bot_id: UUID, use: ApprovalUse) -> bool:
        if use.op != "tool.execute" or use.run_id is None or use.at is None:
            return False
        async with self._database.tenant_transaction(ctx) as conn:
            return (
                await conn.fetchval(
                    _CONSUME, bot_id, use.task_id, use.run_id, use.fingerprint, use.at
                )
                is not None
            )

    @tenant_query
    async def expire(self, ctx: TenantContext, approval_id: UUID, now: datetime) -> Approval | None:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_EXPIRE, approval_id, now)
            if row is not None:
                expired = _approval(row)
                await record_approval(self._database, self._events, ctx, unit, expired, now)
                return expired
            row = await conn.fetchrow(_GET, approval_id)
            return None if row is None else _approval(row)

    @tenant_query
    async def withdraw(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Approval | None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_WITHDRAW, approval_id, now)
            if row is None:
                return None
            closed = _approval(row)
            await record_approval(self._database, self._events, ctx, unit, closed, now)
            return closed


async def record_approval(
    db: Database,
    events: PostgresEventLog,
    ctx: TenantContext,
    unit: DatabaseUnitOfWork,
    approval: Approval,
    now: datetime,
) -> None:
    pending = approval.status == "pending"
    await schedule_notice(db, unit, now, "approval", approval.id, closed=not pending)
    if approval.review is None:
        return
    kind = (
        "approval.requested"
        if pending
        else ("approval.expired" if approval.status == "expired" else "approval.decided")
    )
    actor = (
        EventActor("bot", approval.bot_id, "internal")
        if pending
        else (
            EventActor("user", ctx.user_id, "session")
            if approval.decided_via in ("ui", "reply")
            else EventActor("system", None, "internal")
        )
    )
    await events.append(
        ctx,
        EventDraft(
            Owner.user(ctx.user_id),
            actor,
            kind,
            {
                "approval_id": str(approval.id),
                "bot_id": str(approval.bot_id),
                "status": approval.status,
            },
        ),
        uow=unit,
    )
    job_kind = EXPIRE_APPROVAL if pending else APPLY_APPROVAL
    await PostgresJobQueue(db).enqueue(
        JobDraft(
            "background" if pending else "interactive",
            job_kind,
            approval.review.expires_at if pending else now,
            f"{job_kind}:{approval.id}",
            ctx.user_id,
            {"approval_id": str(approval.id)},
        ),
        now,
        work=unit,
    )


async def close_run_reviews(
    db: Database,
    events: PostgresEventLog,
    ctx: TenantContext,
    unit: DatabaseUnitOfWork,
    run_id: UUID,
    now: datetime,
) -> None:
    conn = unit.connection_for(db, ctx)
    await conn.execute(_DISCARD, run_id)
    for row in await conn.fetch(_CANCEL, run_id, now):
        await record_approval(db, events, ctx, unit, _approval(row), now)
