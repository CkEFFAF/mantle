"""Shared memory commands, serialized with group membership changes."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import Clock, IdSource
from mantle.core.sensitivity import classify
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .events import PostgresEventLog
from .groups_protocol import GroupRole, group_event
from .memory import _item
from .memory_access_record import record_access
from .memory_lineage import snapshot
from .memory_protocol import InvalidMemory, MemoryConflict, MemoryForbidden, MemoryNotFound
from .memory_spaces_protocol import Decision, Proposal, ProposalState, Space, SpaceRules, Submission
from .protocol import Owner, UnitOfWork
from .registry import tenant_query

_ROLE = "SELECT public.mantle_memory_space_role($1)"
_LOCK = "SELECT public.mantle_lock_memory_space($1)"
_RULES = """
    SELECT submit,admin_kinds,forbidden_sensitivity,redact,reader_policy,version
    FROM public.memory_space_rules WHERE owner_id=$1 AND group_id=$1
"""
_SPACES = """
    SELECT g.id,g.name,public.mantle_memory_space_role(g.id) AS role,
        r.submit,r.admin_kinds,r.forbidden_sensitivity,r.redact,r.reader_policy,r.version,
        (SELECT count(*) FROM public.memory_items m
         WHERE m.owner_kind='group' AND m.owner_id=g.id AND m.scope_id='group:'||g.id::text
            AND m.status='active' AND (m.valid_until IS NULL OR m.valid_until>$1)) AS memory_count,
        (SELECT count(*) FROM public.memory_proposals p
         WHERE p.owner_id=g.id AND p.state='pending' AND p.expires_at>$1) AS pending_count
    FROM public.groups g
    LEFT JOIN public.memory_space_rules r ON r.owner_id=g.id AND r.group_id=g.id
    WHERE g.id=ANY($2::uuid[]) AND public.mantle_memory_space_role(g.id) IS NOT NULL
    ORDER BY g.name,g.id
"""
_PUT_RULES = """
    INSERT INTO public.memory_space_rules
        (owner_id,group_id,submit,admin_kinds,forbidden_sensitivity,redact,
         reader_policy,version,updated_at)
    VALUES ($1,$1,$2,$3,$4,$5,$6,1,$7)
    ON CONFLICT (owner_id,group_id) DO UPDATE SET
        submit=excluded.submit,admin_kinds=excluded.admin_kinds,
        forbidden_sensitivity=excluded.forbidden_sensitivity,redact=excluded.redact,
        reader_policy=excluded.reader_policy,version=memory_space_rules.version+1,
        updated_at=excluded.updated_at
    RETURNING submit,admin_kinds,forbidden_sensitivity,redact,reader_policy,version
"""
_PRIVATE_SOURCE = """
    SELECT version,kind,tier,sensitivity FROM public.memory_items
    WHERE owner_kind='user' AND owner_id=$1 AND id=$2 AND status='active'
        AND (valid_until IS NULL OR valid_until>$3)
    FOR SHARE
"""
_ACTIVE_PROJECT = """
    SELECT true FROM public.scopes
    WHERE owner_kind='group' AND owner_id=$1 AND id=$2 AND kind='project' AND status='active'
    FOR SHARE
"""
_BOT = """
    SELECT true FROM public.bots
    WHERE owner_kind='user' AND owner_id=$1 AND id=$2 AND status='active'
    FOR SHARE
"""
_INSERT = """
    INSERT INTO public.memory_proposals
        (owner_id,group_id,id,user_id,source_kind,text,kind,sensitivity,tier,
         rules_version,redacted,approval,created_at,expires_at)
    VALUES ($1,$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
"""
_BIND_SOURCE = """
    INSERT INTO public.memory_proposal_sources
        (owner_id,group_id,proposal_id,source_memory_id,source_version,bot_id)
    VALUES ($1,$2,$3,$4,$5,$6)
"""
_LIST = """
    SELECT p.id,p.group_id,p.user_id,s.bot_id,p.text,p.kind,p.state,p.approval,p.created_at,
        p.result_memory_id,p.decided_by,p.decided_at,p.reason,s.source_memory_id
    FROM public.memory_proposals p
    LEFT JOIN LATERAL public.mantle_memory_proposal_source(p.owner_id,p.id) s ON true
    WHERE p.owner_id=$1 AND ($2::text IS NULL OR p.state=$2)
    ORDER BY p.created_at DESC,p.id DESC LIMIT 500
"""
_ONE = """
    SELECT p.id,p.group_id,p.user_id,s.bot_id,p.text,p.kind,p.state,p.approval,p.created_at,
        p.result_memory_id,p.decided_by,p.decided_at,p.reason,s.source_memory_id
    FROM public.memory_proposals p
    LEFT JOIN LATERAL public.mantle_memory_proposal_source(p.owner_id,p.id) s ON true
    WHERE p.owner_id=$1 AND p.id=$2
"""
_PROPOSAL_GROUP = """
    SELECT group_id FROM public.memory_proposals WHERE id=$1
"""
_PUBLISH = "SELECT public.mantle_publish_memory_proposal($1,$2,$3,$4,$5)"
_EXPIRE = "SELECT public.mantle_expire_memory_proposals($1,$2)"
_RESOLVE = """
    UPDATE public.memory_proposals SET state=$3,decided_by=$4,decided_at=$5,reason=$6
    WHERE owner_id=$1 AND id=$2 AND state='pending'
"""
_RESULT = """
    SELECT * FROM public.memory_items WHERE owner_kind='group' AND owner_id=$1 AND id=$2
"""
_LINEAGE = """
    INSERT INTO public.memory_lineage
        (owner_kind,owner_id,id,memory_id,op,after,actor,evidence,created_at)
    VALUES ('group',$1,$2,$3,$4,$5,$6,'[]'::jsonb,$7)
"""
_EXPIRY = timedelta(days=30)
_WRITERS = frozenset(("owner", "editor"))


def _rules(row: asyncpg.Record | None) -> SpaceRules:
    if row is None or row["version"] is None:
        return SpaceRules()
    return SpaceRules(
        row["submit"],
        tuple(row["admin_kinds"]),
        tuple(row["forbidden_sensitivity"]),
        row["redact"],
        row["reader_policy"],
        row["version"],
    )


def _proposal(row: asyncpg.Record) -> Proposal:
    return Proposal(
        id=row["id"],
        group_id=row["group_id"],
        user_id=row["user_id"],
        bot_id=row["bot_id"],
        text=row["text"],
        kind=row["kind"],
        state=row["state"],
        approval=row["approval"],
        created_at=row["created_at"],
        source_memory_id=row["source_memory_id"],
        result_memory_id=row["result_memory_id"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        reason=row["reason"],
    )


class PostgresMemorySpaceStore:
    def __init__(
        self,
        database: Database,
        clock: Clock,
        ids: IdSource,
        *,
        verify_bot: Callable[[UnitOfWork], Awaitable[str]] | None = None,
    ) -> None:
        self._verify_bot = verify_bot
        self._database = database
        self._events = PostgresEventLog(database, clock)
        self._ids = ids

    @staticmethod
    async def _role(
        conn: Connection, ctx: TenantContext, group_id: UUID, *, lock: bool = False
    ) -> GroupRole:
        if group_id not in ctx.group_ids:
            raise MemoryNotFound
        role = await conn.fetchval(_LOCK if lock else _ROLE, group_id)
        if role is None:
            raise MemoryNotFound
        return cast(GroupRole, role)

    @staticmethod
    async def _one(conn: Connection, group_id: UUID, proposal_id: UUID) -> Proposal:
        row = await conn.fetchrow(_ONE, group_id, proposal_id)
        if row is None:
            raise MemoryNotFound
        return _proposal(row)

    async def _publish(
        self,
        conn: Connection,
        ctx: TenantContext,
        proposal: Proposal,
        now: datetime,
        reason: str | None = None,
    ) -> UUID:
        memory_id = self._ids()
        status = await conn.fetchval(
            _PUBLISH, proposal.group_id, proposal.id, memory_id, now, reason
        )
        if status == "forbidden":
            raise MemoryForbidden
        if status != "published":
            raise MemoryConflict(0)
        row = await conn.fetchrow(_RESULT, proposal.group_id, memory_id)
        if row is None:
            raise MemoryNotFound
        operation = "approve"
        if proposal.approval == "direct":
            operation = "share" if proposal.source_memory_id else "propose"
        item = _item(row)
        await conn.execute(
            _LINEAGE,
            proposal.group_id,
            self._ids(),
            memory_id,
            operation,
            snapshot(item),
            {"kind": "user", "user_id": str(ctx.user_id), "proposal_id": str(proposal.id)},
            now,
        )
        return memory_id

    @tenant_query
    async def spaces(self, ctx: TenantContext, now: datetime) -> list[Space]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SPACES, now, ctx.group_ids)
        return [
            Space(
                row["id"],
                row["name"],
                row["role"],
                _rules(row),
                row["memory_count"],
                row["pending_count"],
            )
            for row in rows
        ]

    @tenant_query
    async def rules(self, ctx: TenantContext, group_id: UUID) -> SpaceRules:
        async with self._database.tenant_transaction(ctx) as conn:
            await self._role(conn, ctx, group_id)
            return _rules(await conn.fetchrow(_RULES, group_id))

    @tenant_query
    async def put_rules(
        self, ctx: TenantContext, group_id: UUID, rules: SpaceRules, now: datetime
    ) -> SpaceRules:
        async with self._database.tenant_transaction(ctx) as conn:
            if await self._role(conn, ctx, group_id, lock=True) != "owner":
                raise MemoryForbidden
            current = _rules(await conn.fetchrow(_RULES, group_id))
            if rules.version != current.version:
                raise MemoryConflict(current.version)
            return _rules(
                await conn.fetchrow(
                    _PUT_RULES,
                    group_id,
                    rules.submit,
                    rules.admin_kinds,
                    rules.forbidden_sensitivity,
                    rules.redact,
                    rules.reader_policy,
                    now,
                )
            )

    @staticmethod
    async def _check_draft(
        conn: Connection, ctx: TenantContext, draft: Submission, rules: SpaceRules, now: datetime
    ) -> None:
        if draft.rules_version != rules.version:
            raise MemoryConflict(rules.version)
        if not draft.text.strip() or len(draft.text) > 500 or "\x00" in draft.text:
            raise InvalidMemory
        if (
            draft.kind == "knowledge"
            or draft.sensitivity == "sensitive"
            or draft.sensitivity in rules.forbidden_sensitivity
            or classify(draft.text) == "sensitive"
            or (rules.redact and not draft.redacted)
        ):
            raise MemoryForbidden
        if draft.source_memory_id is None:
            if draft.source_version is not None or not draft.redacted or draft.tier != "observed":
                raise InvalidMemory
            if draft.bot_id is not None and not await conn.fetchval(
                _BOT, ctx.user_id, draft.bot_id
            ):
                raise MemoryNotFound
            return
        if draft.bot_id is not None or draft.source_version is None:
            raise InvalidMemory
        source = await conn.fetchrow(_PRIVATE_SOURCE, ctx.user_id, draft.source_memory_id, now)
        if source is None:
            raise MemoryNotFound
        if source["version"] != draft.source_version:
            raise MemoryConflict(source["version"])
        if (
            source["kind"] != draft.kind
            or source["tier"] != draft.tier
            or (source["sensitivity"] == "personal" and draft.sensitivity != "personal")
            or source["sensitivity"] == "sensitive"
        ):
            raise MemoryForbidden

    @tenant_query
    async def submit(self, ctx: TenantContext, draft: Submission, now: datetime) -> Proposal:
        group = draft.group_id
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            if await self._role(conn, ctx, group, lock=True) not in _WRITERS:
                raise MemoryForbidden
            rules = _rules(await conn.fetchrow(_RULES, group))
            await self._check_draft(conn, ctx, draft, rules, now)
            if draft.bot_id is not None and self._verify_bot is not None:
                project = await self._verify_bot(unit)
                if not await conn.fetchval(_ACTIVE_PROJECT, group, project):
                    raise MemoryNotFound
            approval = rules.approval(draft.kind)
            if approval == "direct" and draft.bot_id is not None:
                approval = "self_confirm"
            proposal_id = self._ids()
            source = "manual"
            if draft.source_memory_id is not None:
                source = "memory"
            elif draft.bot_id is not None:
                source = "bot"
            await conn.execute(
                _INSERT,
                group,
                proposal_id,
                ctx.user_id,
                source,
                draft.text,
                draft.kind,
                draft.sensitivity,
                draft.tier,
                draft.rules_version,
                draft.redacted,
                approval,
                now,
                now + _EXPIRY,
            )
            if source != "manual":
                await conn.execute(
                    _BIND_SOURCE,
                    ctx.user_id,
                    group,
                    proposal_id,
                    draft.source_memory_id,
                    draft.source_version,
                    draft.bot_id,
                )
            await self._events.append(
                ctx,
                group_event(
                    ctx.user_id, "memory.proposal.created", group, proposal_id=str(proposal_id)
                ),
                uow=unit,
            )
            if draft.source_memory_id is not None:
                # Only the source owner may learn the private identifier.
                await record_access(
                    conn,
                    ctx,
                    now,
                    "share",
                    (draft.source_memory_id,),
                    decision="allow" if approval == "direct" else "ask",
                )
            if approval != "direct":
                await record_access(
                    conn,
                    ctx,
                    now,
                    "propose",
                    owner=Owner.group(group),
                    scope=f"group:{group}",
                    bot_id=draft.bot_id,
                    decision="ask",
                )
            if approval == "direct":
                pending = await self._one(conn, group, proposal_id)
                memory_id = await self._publish(conn, ctx, pending, now)
                await record_access(
                    conn,
                    ctx,
                    now,
                    "share" if draft.source_memory_id else "propose",
                    (memory_id,),
                    owner=Owner.group(group),
                    scope=f"group:{group}",
                )
                await self._events.append(
                    ctx,
                    group_event(
                        ctx.user_id,
                        "memory.shared",
                        group,
                        proposal_id=str(proposal_id),
                        memory_id=str(memory_id),
                    ),
                    uow=unit,
                )
            return await self._one(conn, group, proposal_id)

    @tenant_query
    async def proposals(
        self, ctx: TenantContext, group_id: UUID, state: ProposalState | None, now: datetime
    ) -> list[Proposal]:
        async with self._database.tenant_transaction(ctx) as conn:
            await self._role(conn, ctx, group_id)
            await conn.fetchval(_EXPIRE, group_id, now)
            return [_proposal(row) for row in await conn.fetch(_LIST, group_id, state)]

    @tenant_query
    async def decide(
        self,
        ctx: TenantContext,
        proposal_id: UUID,
        decision: Decision,
        reason: str | None,
        now: datetime,
    ) -> Proposal:
        if reason is not None and (len(reason) > 200 or "\x00" in reason):
            raise InvalidMemory
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            group: UUID | None = await conn.fetchval(_PROPOSAL_GROUP, proposal_id)
            if group is None:
                raise MemoryNotFound
            role = await self._role(conn, ctx, group, lock=True)
            proposal = await self._one(conn, group, proposal_id)
            own = proposal.user_id == ctx.user_id
            allowed = (
                own
                if decision == "withdraw" or proposal.approval == "self_confirm"
                else (role == "owner")
            )
            if role not in _WRITERS or not allowed:
                raise MemoryForbidden
            await conn.fetchval(_EXPIRE, group, now)
            pending = await self._one(conn, group, proposal_id)
            if pending.state == "pending":
                if decision == "approve":
                    memory_id = await self._publish(conn, ctx, pending, now, reason)
                    await record_access(
                        conn,
                        ctx,
                        now,
                        "approve",
                        (memory_id,),
                        owner=Owner.group(group),
                        scope=f"group:{group}",
                        decision="approved_once",
                    )
                    await self._events.append(
                        ctx,
                        group_event(
                            ctx.user_id,
                            "memory.shared",
                            group,
                            proposal_id=str(proposal_id),
                            memory_id=str(memory_id),
                        ),
                        uow=unit,
                    )
                else:
                    await record_access(
                        conn,
                        ctx,
                        now,
                        "reject",
                        owner=Owner.group(group),
                        scope=f"group:{group}",
                        decision="deny",
                    )
                    state = "withdrawn" if decision == "withdraw" else "rejected"
                    await conn.execute(
                        _RESOLVE, group, proposal_id, state, ctx.user_id, now, reason
                    )
                await self._events.append(
                    ctx,
                    group_event(
                        ctx.user_id, "memory.proposal.decided", group, proposal_id=str(proposal_id)
                    ),
                    uow=unit,
                )
                return await self._one(conn, group, proposal_id)
        raise MemoryConflict(0)
