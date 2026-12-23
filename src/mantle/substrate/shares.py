"""PostgreSQL invitations and guest projections for shared devices."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .devices_protocol import CapabilityAd
from .events import PostgresEventLog
from .protocol import UnitOfWork, validate_scope_limit
from .registry import tenant_query
from .shares_protocol import (
    AmbiguousConfirmation,
    GrantChanges,
    GuestActivity,
    GuestStage,
    Invitation,
    InvitationLimit,
    SharedDevice,
    SharedGrant,
    can_run_guest,
    guest_event,
    share_event,
)

_GRANT = TypeAdapter(SharedGrant)
_INVITE = Literal["invitation.redeemed", "invitation.confirmed"]
_GRANT_EVENT = Literal["grant.created", "grant.changed", "grant.revoked"]


class PostgresSharingStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    async def _notify(
        self,
        conn: Connection,
        grant: SharedGrant,
        actor: UUID,
        *,
        invitation: _INVITE | None = None,
        event: _GRANT_EVENT | None = None,
    ) -> None:
        for owner in (grant.owner_id, grant.grantee_id):
            async with self._database.claimed_user(conn, owner):
                if invitation is not None:
                    await self._events._insert(
                        conn,
                        share_event(
                            owner,
                            actor,
                            invitation,
                            {
                                "device_id": str(grant.device_id),
                                "invitation_id": str(grant.invitation_id),
                            },
                        ),
                    )
                if event is not None:
                    await self._events._insert(
                        conn,
                        share_event(
                            owner,
                            actor,
                            event,
                            {
                                "device_id": str(grant.device_id),
                                "grant_id": str(grant.id),
                                "grantee_id": str(grant.grantee_id),
                            },
                        ),
                    )

    @tenant_query
    async def invite(
        self,
        ctx: TenantContext,
        invitation: Invitation,
        digest: bytes,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        if ctx.user_id != invitation.owner_id:
            return False
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            inserted = await conn.fetchval(
                """
                INSERT INTO public.device_invitations (
                    id, device_id, owner_kind, owner_id, code_hash, permissions, created_at,
                    code_expires_at, access_ends_at, max_uses, requires_confirmation
                )
                SELECT $1, d.id, 'user', d.owner_id, $3, $4, $5, $6, $7, $8, $9
                FROM public.devices AS d WHERE d.id = $2 AND d.revoked_at IS NULL AND d.owner_id = $10
                FOR UPDATE OF d
                RETURNING id
                """,
                invitation.id,
                invitation.device_id,
                digest,
                invitation.permissions,
                invitation.created_at,
                invitation.code_expires_at,
                invitation.access_ends_at,
                invitation.max_uses,
                invitation.requires_confirmation,
                ctx.user_id,
            )
            if inserted is None:
                return False
            await self._events.append(
                ctx,
                share_event(
                    ctx.user_id,
                    ctx.user_id,
                    "invitation.created",
                    {"device_id": str(invitation.device_id), "invitation_id": str(invitation.id)},
                ),
                uow=unit,
            )
            return True

    @tenant_query
    async def redeem(
        self, ctx: TenantContext, digest: bytes, grant_id: UUID, now: datetime
    ) -> SharedGrant | None:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                row = await conn.fetchrow(
                    "SELECT * FROM public.mantle_redeem_invitation($1, $2, $3, $4)",
                    digest,
                    grant_id,
                    ctx.user_id,
                    now,
                )
            if row is None or row["outcome"] == "not_found":
                return None
            if row["outcome"] == "rate_limited":
                raise InvitationLimit
            grant = _GRANT.validate_python(row["grant_data"])
            await self._notify(
                conn,
                grant,
                ctx.user_id,
                invitation="invitation.redeemed",
                event="grant.created" if grant.state == "active" else None,
            )
            return grant

    @tenant_query
    async def confirm(
        self,
        ctx: TenantContext,
        invitation_id: UUID,
        grantee: UUID | None,
        approve: bool,
        now: datetime,
    ) -> SharedGrant | None:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                rows = await conn.fetch(
                    """
                    SELECT g.id FROM public.device_grants AS g
                    JOIN public.devices AS d ON d.id = g.device_id AND d.owner_id = g.owner_id
                    WHERE g.owner_id = $1 AND g.invitation_id = $2 AND d.revoked_at IS NULL
                      AND ($3::uuid IS NULL OR g.grantee_id = $3)
                      AND g.state = 'pending_confirmation' AND g.revoked_at IS NULL
                      AND (g.ends_at IS NULL OR g.ends_at > $4)
                    ORDER BY g.id LIMIT 2 FOR UPDATE OF g, d
                    """,
                    ctx.user_id,
                    invitation_id,
                    grantee,
                    now,
                )
                if not rows:
                    return None
                if len(rows) != 1:
                    raise AmbiguousConfirmation
                row = await conn.fetchrow(
                    """
                    UPDATE public.device_grants SET state = $2, starts_at = $3
                    WHERE id = $1 RETURNING *
                    """,
                    rows[0]["id"],
                    "active" if approve else "rejected",
                    now if approve else None,
                )
            grant = _GRANT.validate_python(dict(row)) if row is not None else None
            if grant is not None:
                await self._notify(
                    conn,
                    grant,
                    ctx.user_id,
                    invitation="invitation.confirmed",
                    event="grant.created" if approve else None,
                )
            return grant

    @tenant_query
    async def change(
        self, ctx: TenantContext, grant_id: UUID, changes: GrantChanges, now: datetime
    ) -> SharedGrant | None:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                row = await conn.fetchrow(
                    """
                    UPDATE public.device_grants SET permissions = COALESCE($3, permissions),
                        ends_at = CASE WHEN $4 THEN $5 ELSE ends_at END,
                        grace_seconds = COALESCE($6, grace_seconds)
                    WHERE id = $1 AND owner_id = $2 AND revoked_at IS NULL AND state <> 'rejected'
                      AND (ends_at IS NULL OR ends_at > $7)
                    RETURNING *
                    """,
                    grant_id,
                    ctx.user_id,
                    changes.permissions,
                    changes.set_end,
                    changes.ends_at,
                    changes.grace_seconds,
                    now,
                )
            grant = _GRANT.validate_python(dict(row)) if row is not None else None
            if grant is not None:
                await self._notify(conn, grant, ctx.user_id, event="grant.changed")
            return grant

    @tenant_query
    async def revoke(self, ctx: TenantContext, grant_id: UUID, now: datetime) -> SharedGrant | None:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                row = await conn.fetchrow(
                    """
                    UPDATE public.device_grants SET revoked_at = $3
                    WHERE id = $1 AND owner_id = $2 AND revoked_at IS NULL AND state <> 'rejected'
                    RETURNING *
                    """,
                    grant_id,
                    ctx.user_id,
                    now,
                )
            grant = _GRANT.validate_python(dict(row)) if row is not None else None
            if grant is not None:
                await self._notify(conn, grant, ctx.user_id, event="grant.revoked")
            return grant

    @tenant_query
    async def guest_history(self, ctx: TenantContext, device_id: UUID) -> list[GuestActivity]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """
                SELECT ts, payload->>'job_id' AS job_id, payload->>'grantee_id' AS grantee_id, payload->>'stage' AS stage
                FROM public.events WHERE owner_kind='user' AND owner_id=$1 AND type='guest.job'
                AND payload->>'device_id'=$2 ORDER BY id DESC LIMIT 20
            """,
                ctx.user_id,
                str(device_id),
            )
        return [
            GuestActivity(UUID(r["job_id"]), UUID(r["grantee_id"]), r["stage"], r["ts"])
            for r in rows
        ]

    @tenant_query
    async def guest_job(
        self,
        ctx: TenantContext,
        device_id: UUID,
        grant_id: UUID,
        job: UUID,
        stage: GuestStage,
        now: datetime,
    ) -> bool:
        """Bind both audit entries to the same grant. Revocation can only close a job."""
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                # A guest has a read projection but cannot lock an owner's grant.
                owner_id = await conn.fetchval(
                    """
                    SELECT owner_id FROM public.device_grants
                    WHERE id=$1 AND device_id=$2 AND grantee_id=$3
                """,
                    grant_id,
                    device_id,
                    ctx.user_id,
                )
            if owner_id is None:
                return False
            async with self._database.claimed_user(conn, owner_id):
                row = await conn.fetchrow(
                    """
                    SELECT * FROM public.device_grants
                    WHERE id=$1 AND device_id=$2 AND grantee_id=$3 AND owner_id=$4
                    FOR SHARE
                """,
                    grant_id,
                    device_id,
                    ctx.user_id,
                    owner_id,
                )
            if not row:
                return False
            grant = _GRANT.validate_python(dict(row))
            if stage != "cancelled":
                if not can_run_guest(grant, now):
                    return False
                async with self._database.claimed_user(conn, ctx.user_id):
                    if not await conn.fetchval(
                        """
                        SELECT 1 FROM public.mantle_guest_devices($1,$2,$3,NULL,1) AS d
                        WHERE d.owner_id=$4
                    """,
                        ctx.user_id,
                        now,
                        device_id,
                        owner_id,
                    ):
                        return False
            for owner in (grant.owner_id, grant.grantee_id):
                async with self._database.claimed_user(conn, owner):
                    await self._events._insert(conn, guest_event(owner, grant, job, stage))
            return True

    @tenant_query
    async def grants(self, ctx: TenantContext, device_id: UUID) -> list[SharedGrant]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                "SELECT * FROM public.device_grants WHERE device_id = $1 ORDER BY created_at, id",
                device_id,
            )
        return [_GRANT.validate_python(dict(row)) for row in rows]

    @tenant_query
    async def grantee_names(self, ctx: TenantContext, device_id: UUID) -> dict[UUID, str]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """
                SELECT person.user_id, person.username
                FROM (SELECT DISTINCT grantee_id FROM public.device_grants
                      WHERE device_id = $1 AND owner_id = $2) AS shared
                CROSS JOIN LATERAL public.mantle_chat_user(NULL, shared.grantee_id) AS person
                """,
                device_id,
                ctx.user_id,
            )
        return {row["user_id"]: row["username"] for row in rows}

    @tenant_query
    async def shared_devices(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        device_id: UUID | None = None,
        before: UUID | None = None,
        limit: int = 50,
    ) -> list[SharedDevice]:
        validate_scope_limit(limit)
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                "SELECT * FROM public.mantle_guest_devices($1, $2, $3, $4, $5)",
                ctx.user_id,
                now,
                device_id,
                before,
                limit,
            )
        return [
            SharedDevice(
                row["id"],
                row["owner_id"],
                row["name"],
                row["status"],
                row["last_seen_at"],
                row["permissions"],
                row["inventory"],
                row["inventory_hash"],
                tuple(row["excluded"]) if row["excluded"] is not None else None,
                row["last_inventory_at"],
            )
            for row in rows
        ]

    @tenant_query
    async def shared_capabilities(
        self, ctx: TenantContext, device_id: UUID, now: datetime
    ) -> list[CapabilityAd]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                "SELECT * FROM public.mantle_guest_capabilities($1, $2, $3)",
                ctx.user_id,
                device_id,
                now,
            )
        return [CapabilityAd(**dict(row)) for row in rows]

    @tenant_query
    async def edit_shared(
        self,
        ctx: TenantContext,
        device_id: UUID,
        now: datetime,
        *,
        name: str | None,
        labels: tuple[str, ...] | None,
    ) -> bool:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                owner_id = await conn.fetchval(
                    "SELECT public.mantle_edit_shared_device($1, $2, $3, $4, $5)",
                    ctx.user_id,
                    device_id,
                    now,
                    name,
                    labels,
                )
            if owner_id is None:
                return False
            for owner in (owner_id, ctx.user_id):
                async with self._database.claimed_user(conn, owner):
                    await self._events._insert(
                        conn,
                        share_event(
                            owner, ctx.user_id, "device.updated", {"device_id": str(device_id)}
                        ),
                    )
            return True
