"""Version-bound consent. The memory row serializes decisions with edits/revocations."""

from datetime import datetime
from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext

from .database import Database
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .memory_access_record import record_access
from .memory_grants_protocol import Decision, MemoryGrant
from .memory_protocol import InvalidMemory, MemoryConflict, MemoryNotFound
from .protocol import Owner
from .registry import tenant_query

_ELIGIBLE = """
    SELECT m.id,m.version FROM public.memory_items m
    JOIN public.bots b ON b.owner_id=m.owner_id AND b.id=$2
    JOIN public.scopes s ON s.owner_id=m.owner_id AND s.id=m.scope_id
    WHERE m.owner_kind='user' AND m.owner_id=$1 AND m.id=ANY($3::uuid[])
      AND m.sensitivity='sensitive' AND m.status='active' AND s.status='active'
      AND (m.valid_until IS NULL OR m.valid_until>$4)
      AND public.memory_bot_allowed(m,b.id)
      AND (m.scope_id='user:'||m.owner_id::text OR m.scope_id=b.scope_id
          OR starts_with(m.scope_id,b.scope_id||'/') OR EXISTS (
              SELECT FROM unnest(b.projects) p
              WHERE m.scope_id=p OR starts_with(m.scope_id,p||'/')
          ))
    ORDER BY m.id FOR UPDATE OF m
"""
_LIVE = """
    SELECT FROM public.runs WHERE owner_id=$1 AND bot_id=$2
      AND id=$3 AND ended_at IS NULL FOR SHARE
"""
_REQUEST = """
    INSERT INTO public.memory_access_requests(owner_kind,owner_id,id,bot_id,run_id,created_at)
    VALUES ('user',$1,$2,$3,$4,$5)
    ON CONFLICT (owner_id,owner_kind,run_id) DO NOTHING RETURNING id
"""
_PENDING = """
    INSERT INTO public.memory_read_grants(
        owner_kind,owner_id,memory_id,bot_id,memory_version,run_id,state,created_at
    )
    SELECT 'user',$1,m.id,$2,m.version,$3,'pending',$5
    FROM public.memory_items m WHERE m.owner_id=$1 AND m.id=ANY($4::uuid[])
    AND NOT public.memory_bot_readable(m,$2,$3) RETURNING memory_id
"""
_GRANTS = """
    SELECT g.* FROM public.memory_read_grants g
    JOIN public.memory_items m ON (m.id,m.owner_id,m.version)=(g.memory_id,g.owner_id,g.memory_version)
    WHERE g.owner_id=$1 AND ($2::uuid IS NULL OR g.memory_id=$2)
      AND ($4::text[] IS NULL OR EXISTS (
        SELECT FROM unnest($4) AS r WHERE m.scope_id=r OR starts_with(m.scope_id,r||'/')
      ))
      AND m.status='active' AND m.sensitivity='sensitive'
      AND (m.valid_until IS NULL OR m.valid_until>$3) AND g.state<>'denied'
      AND (g.run_id IS NULL OR EXISTS(
          SELECT FROM public.runs r WHERE r.owner_id=g.owner_id AND r.id=g.run_id
          AND r.bot_id=g.bot_id AND r.ended_at IS NULL
      ))
    ORDER BY (g.state='pending') DESC,g.created_at DESC,g.memory_id,g.bot_id,g.run_id LIMIT 500
"""
_FIND = """
    SELECT g.run_id FROM public.memory_read_grants g
    JOIN public.runs r ON r.owner_id=g.owner_id AND r.bot_id=g.bot_id AND r.id=g.run_id
    WHERE g.owner_id=$1 AND g.memory_id=$2 AND g.bot_id=$3 AND g.memory_version=$4
      AND ($5::uuid IS NULL OR g.run_id=$5) AND g.state='pending' AND r.ended_at IS NULL
    ORDER BY g.run_id LIMIT 2 FOR SHARE OF r
"""
_DECIDE = """
    UPDATE public.memory_read_grants SET state=$5,decided_at=$6
    WHERE owner_id=$1 AND memory_id=$2 AND bot_id=$3 AND run_id=$4 AND state='pending'
    RETURNING run_id
"""
_ALWAYS = """
    INSERT INTO public.memory_read_grants(
        owner_kind,owner_id,memory_id,bot_id,memory_version,state,created_at,decided_at
    ) VALUES ('user',$1,$2,$3,$4,'approved',$5,$5)
"""
_CLEAR = """
    DELETE FROM public.memory_read_grants WHERE owner_id=$1 AND memory_id=$2 AND bot_id=$3
    RETURNING memory_id
"""
_LOCK = """
    SELECT version FROM public.memory_items WHERE owner_id=$1 AND owner_kind='user'
    AND id=$2 FOR UPDATE
"""


class PostgresMemoryGrantStore:
    def __init__(self, database: Database, clock: Clock, ids: IdSource) -> None:
        self._database = database
        self._events = PostgresEventLog(database, clock)
        self._ids = ids

    @tenant_query
    async def request(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        run_id: UUID,
        memory_ids: tuple[UUID, ...],
        now: datetime,
    ) -> bool:
        if not memory_ids:
            return False
        user = ctx.user_id
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            rows = await conn.fetch(
                _ELIGIBLE, user, bot_id, list(dict.fromkeys(memory_ids))[:32], now
            )
            if not rows or await conn.fetchrow(_LIVE, user, bot_id, run_id) is None:
                return False
            batch = self._ids()
            if await conn.fetchval(_REQUEST, user, batch, bot_id, run_id, now) is None:
                return False
            pending = await conn.fetch(
                _PENDING, user, bot_id, run_id, [row["id"] for row in rows], now
            )
            if not pending:
                return False
            await record_access(
                conn,
                ctx,
                now,
                "reveal_sensitive",
                tuple(r["memory_id"] for r in pending),
                bot_id=bot_id,
                run_id=run_id,
                decision="ask",
            )
            await self._events.append(
                ctx,
                EventDraft(
                    Owner.user(user),
                    EventActor("bot", bot_id, "internal"),
                    "memory.sensitive_requested",
                    {
                        "user_id": str(user),
                        "bot_id": str(bot_id),
                        "run_id": str(run_id),
                        "approval_id": str(batch),
                        "count": len(pending),
                    },
                    f"user:{user}",
                ),
                uow=unit,
            )
            return True

    @tenant_query
    async def grants(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        memory_id: UUID | None = None,
        roots: tuple[str, ...] | None = None,
    ) -> tuple[MemoryGrant, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_GRANTS, ctx.user_id, memory_id, now, roots)
        return tuple(
            MemoryGrant(
                r["memory_id"],
                r["memory_version"],
                r["bot_id"],
                r["run_id"],
                r["state"],
                r["created_at"],
            )
            for r in rows
        )

    @tenant_query
    async def decide(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        bot_id: UUID,
        decision: Decision,
        now: datetime,
        *,
        run_id: UUID | None = None,
        version: int | None = None,
    ) -> None:
        user = ctx.user_id
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            if decision == "revoke":
                current = await conn.fetchval(_LOCK, user, memory_id)
                if current is None or not await conn.fetch(_CLEAR, user, memory_id, bot_id):
                    raise MemoryNotFound
            else:
                rows = await conn.fetch(_ELIGIBLE, user, bot_id, [memory_id], now)
                if not rows:
                    raise MemoryNotFound
                current = rows[0]["version"]
                if version is not None and version != current:
                    raise MemoryConflict(current)
                if decision in ("once", "deny") or run_id is not None:
                    pending = await conn.fetch(_FIND, user, memory_id, bot_id, current, run_id)
                    if not pending:
                        raise MemoryNotFound
                    if len(pending) != 1:
                        raise InvalidMemory
                    run_id = pending[0]["run_id"]
                if decision == "always":
                    await conn.fetch(_CLEAR, user, memory_id, bot_id)
                    await conn.execute(_ALWAYS, user, memory_id, bot_id, current, now)
                elif decision in ("once", "deny"):
                    state = "approved" if decision == "once" else "denied"
                    if (
                        await conn.fetchval(_DECIDE, user, memory_id, bot_id, run_id, state, now)
                        is None
                    ):
                        raise MemoryNotFound
                else:
                    raise InvalidMemory
            await record_access(
                conn,
                ctx,
                now,
                "reject" if decision in ("deny", "revoke") else "approve",
                (memory_id,),
                run_id=run_id if decision != "revoke" else None,
                decision="approved_once"
                if decision == "once"
                else "approved_always"
                if decision == "always"
                else "deny",
            )
            await self._events.append(
                ctx,
                EventDraft(
                    Owner.user(user),
                    EventActor("user", user, "session"),
                    "memory.sensitive_decided",
                    {
                        "user_id": str(user),
                        "bot_id": str(bot_id),
                        "memory_id": str(memory_id),
                        "decision": decision,
                    },
                    f"user:{user}",
                ),
                uow=unit,
            )
