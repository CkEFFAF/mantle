"""Private device agent catalog. Never persist process arguments or authentication data."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .agents_protocol import Adapter, AgentMissing, AgentSession
from .database import Database
from .registry import tenant_query

_LEASE = """
 SELECT r.id FROM public.runs r JOIN public.agent_installs i ON i.owner_id=r.owner_id
 JOIN public.devices d ON d.owner_id=i.owner_id AND d.id=i.device_id
 WHERE r.id=$1 AND r.status='running' AND r.lease_epoch=$2 AND i.id=$3
 AND (r.lease_expires_at IS NULL OR r.lease_expires_at>$4)
 AND d.revoked_at IS NULL AND ($5 OR i.available)
 FOR SHARE OF r,i,d
"""


class PostgresAgentStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def refresh(
        self, ctx: TenantContext, device: UUID, items: list[Adapter], at: datetime
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(
                "SELECT id FROM public.devices WHERE id=$1 AND revoked_at IS NULL FOR UPDATE",
                device,
            ):
                raise AgentMissing
            await conn.execute(
                "UPDATE public.agent_installs SET available=false,detected_at=$2 WHERE device_id=$1 AND detected_at<=$2",
                device,
                at,
            )
            if items:
                await conn.executemany(
                    """
                   INSERT INTO public.agent_installs(owner_kind,owner_id,id,device_id,adapter,tier,version,auth_status,available,detected_at)
                   VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8,$9)
                   ON CONFLICT(owner_id,device_id,adapter) DO UPDATE SET
                        tier=EXCLUDED.tier,version=EXCLUDED.version,auth_status=EXCLUDED.auth_status,available=EXCLUDED.available,detected_at=EXCLUDED.detected_at
                   WHERE agent_installs.detected_at<=EXCLUDED.detected_at
                """,
                    [
                        (
                            ctx.user_id,
                            i.id,
                            device,
                            i.adapter,
                            i.tier,
                            i.version,
                            i.auth_status,
                            i.available,
                            at,
                        )
                        for i in items
                    ],
                )

    @tenant_query
    async def installs(self, ctx: TenantContext, device: UUID) -> list[Adapter]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                Adapter(
                    r["id"],
                    r["adapter"],
                    r["tier"],
                    r["version"],
                    r["auth_status"],
                    r["available"],
                    r["detected_at"],
                )
                for r in await conn.fetch(
                    "SELECT * FROM public.agent_installs WHERE device_id=$1 ORDER BY adapter",
                    device,
                )
            ]

    @tenant_query
    async def start(self, ctx: TenantContext, session: AgentSession) -> None:
        s = session
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(
                _LEASE, s.run_id, s.lease_epoch, s.install_id, s.started_at, False
            ):
                raise AgentMissing
            try:
                await conn.execute(
                    """
                    INSERT INTO public.agent_sessions(owner_kind,owner_id,id,install_id,run_id,lease_epoch,workspace,status,usage,started_at)
                    VALUES('user',$1,$2,$3,$4,$5,$6,'running','{}',$7)
                """,
                    ctx.user_id,
                    s.id,
                    s.install_id,
                    s.run_id,
                    s.lease_epoch,
                    s.workspace,
                    s.started_at,
                )
            except asyncpg.UniqueViolationError:
                raise AgentMissing from None

    @tenant_query
    async def finish(self, ctx: TenantContext, session: AgentSession) -> None:
        s = session
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(
                _LEASE, s.run_id, s.lease_epoch, s.install_id, s.finished_at, True
            ):
                raise AgentMissing
            if not await conn.fetchval(
                """
                UPDATE public.agent_sessions SET workspace=$5,status=$6,usage=$7,external_session_id=$8,finished_at=$9
                WHERE id=$1 AND install_id=$2 AND run_id=$3 AND lease_epoch=$4 AND status='running' RETURNING id
            """,
                s.id,
                s.install_id,
                s.run_id,
                s.lease_epoch,
                s.workspace,
                s.status,
                s.usage or {},
                s.external_session_id,
                s.finished_at,
            ):
                raise AgentMissing

    @tenant_query
    async def sessions(self, ctx: TenantContext, device: UUID) -> list[AgentSession]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """
                SELECT s.* FROM public.agent_sessions s JOIN public.agent_installs i ON s.owner_id=i.owner_id AND i.id=s.install_id
                WHERE i.device_id=$1 ORDER BY s.started_at DESC,s.id DESC LIMIT 50
            """,
                device,
            )
            return [
                AgentSession(
                    r["id"],
                    r["install_id"],
                    r["run_id"],
                    r["lease_epoch"],
                    r["workspace"],
                    r["started_at"],
                    r["status"],
                    r["external_session_id"],
                    r["usage"] or None,
                    r["finished_at"],
                )
                for r in rows
            ]
