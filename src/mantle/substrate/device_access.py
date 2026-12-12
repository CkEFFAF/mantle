"""PostgreSQL folder grants and approvals."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .device_access_protocol import (
    AccessNotFound,
    Approval,
    ApprovalDraft,
    ApprovalStatus,
    ApprovalUse,
    FolderGrant,
    OpClass,
    covers,
)
from .inbox_delivery import schedule_notice
from .registry import tenant_query

_GRANT = "id, device_id, root, op_class, bot_id, uses_left, created_at, approval_id"
_APPROVAL = """id, device_id, bot_id, task_id, run_id, op, op_class, path, detail, status,
      remember, message_id, created_at, decided_at"""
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
      AND (approval_id IS NULL OR EXISTS (
        SELECT 1 FROM public.approvals AS a
        WHERE a.id = g.approval_id AND a.task_id = $4 AND a.op = $5 AND a.path = $6
          AND a.detail->>'fingerprint' = $7 AND a.status = 'approved'
      ))
    ORDER BY uses_left IS NOT NULL, created_at
    FOR UPDATE
"""
_SPEND = """
    UPDATE public.device_folder_grants SET uses_left = uses_left - 1
    WHERE id = $1 AND uses_left > 0
"""
_SPENT = "DELETE FROM public.device_folder_grants WHERE id = $1 AND uses_left = 0"
_REQUEST = f"""
    INSERT INTO public.approvals
      (id, owner_kind, owner_id, device_id, bot_id, task_id, run_id, op, op_class, path, detail,
       created_at)
    VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
    RETURNING {_APPROVAL}
"""
_ATTACH = "UPDATE public.approvals SET message_id = $2 WHERE id = $1"
_LIST = f"""
    SELECT {_APPROVAL} FROM public.approvals
    WHERE ($1::text IS NULL OR status = $1)
    ORDER BY created_at DESC, id DESC LIMIT $2
"""
_GET = f"SELECT {_APPROVAL} FROM public.approvals WHERE id = $1"
_DECIDE = f"""
    UPDATE public.approvals SET status = $2, remember = $3, decided_at = $4
    WHERE id = $1 AND status = 'pending'
    RETURNING {_APPROVAL}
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
    )


class PostgresDeviceAccessStore:
    def __init__(self, database: Database) -> None:
        self._database = database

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
            )
            for row in rows:
                found = _grant(row)
                if not covers(found.root, path):
                    continue
                if consume and found.uses_left is not None:
                    await conn.execute(_SPEND, found.id)
                    await conn.execute(_SPENT, found.id)
                return found.root
        return None

    @tenant_query
    async def request(self, ctx: TenantContext, draft: ApprovalDraft, now: datetime) -> Approval:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            try:
                async with conn.transaction():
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
                    )
            except asyncpg.ForeignKeyViolationError:
                raise AccessNotFound from None
            await schedule_notice(self._database, unit, now, "approval", draft.id)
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
    ) -> Approval:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(
                _DECIDE, approval_id, "approved" if approve else "denied", remember, now
            )
            if row is None:
                raise AccessNotFound
            decided = _approval(row)
            if approve:
                await conn.execute(
                    _ADD,
                    grant_id,
                    ctx.user_id,
                    decided.device_id,
                    decided.path,
                    decided.op_class,
                    decided.bot_id,
                    None if remember else 1,
                    now,
                    None if remember else decided.id,
                )
            await schedule_notice(self._database, unit, now, "approval", approval_id, closed=True)
        return decided
