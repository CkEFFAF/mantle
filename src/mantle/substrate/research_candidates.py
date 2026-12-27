"""Research candidate storage. Only the owner can adopt a pending proposal as a draft."""

import json
from copy import deepcopy
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection
from .device_access_protocol import operation_fingerprint
from .protocol import UnitOfWork
from .registry import tenant_query
from .research_audit import audit_change
from .research_candidates_protocol import (
    Candidate,
    CandidateConflict,
    CandidateDecision,
    CandidateNotFound,
    CandidateStatus,
    InvalidCandidate,
    check_candidate,
)
from .research_changes import ResearchChanges
from .review_returns import arrived

DOC_DRAFT = "research.doc.draft"
_FIELDS = "id,scope_id,bot_id,run_id,tool,proposal,created_at,status,version,decided_at,auto"
_LIVE = """
    SELECT t.id FROM public.bots b
    JOIN public.scopes s ON s.owner_id=b.owner_id AND s.owner_kind=b.owner_kind
    JOIN public.tasks t ON t.owner_id=b.owner_id AND t.bot_id=b.id
    JOIN public.scopes ts ON ts.owner_id=b.owner_id AND ts.id=t.scope_id
    JOIN public.runs r ON r.owner_id=t.owner_id AND r.task_id=t.id AND r.bot_id=b.id
    WHERE b.owner_id=$1 AND b.id=$2 AND b.status='active' AND b.version=$3
      AND s.id=$4 AND s.id=ANY(b.projects) AND s.kind='project' AND s.status='active'
      AND ts.status='active' AND (t.scope_id=s.id OR (
          ts.kind='task' AND starts_with(t.scope_id,s.id)
          AND substr(t.scope_id,char_length(s.id)+1) ~ '^(/task:[a-z0-9-]{1,64})+$'
      ))
      AND t.status='running' AND r.status='running' AND r.id=$5
      AND r.lease_epoch=$6 AND r.lease_expires_at>$7
      AND ($8::uuid IS NULL OR t.conversation_id=$8)
    FOR SHARE OF b,s,t,ts,r
"""
_INSERT = (
    "INSERT INTO public.research_candidates"
    " (owner_kind,owner_id,id,scope_id,bot_id,run_id,tool,proposal,fingerprint,created_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT DO NOTHING RETURNING " + _FIELDS
)
_SELECT = "SELECT " + _FIELDS + " FROM public.research_candidates WHERE owner_id=$1 AND scope_id=$2"
_REPEAT = _SELECT + " AND run_id=$3 AND tool=$4 AND fingerprint=$5 AND bot_id=$6"
_GET = _SELECT + " AND id=$3"
_LIST = _SELECT + " AND ($3::text IS NULL OR status=$3) ORDER BY created_at DESC,id DESC LIMIT 100"
_DECIDE = (
    "UPDATE public.research_candidates SET status=$4,version=version+1,decided_at=$5,auto=$7"
    " WHERE owner_id=$1 AND scope_id=$2 AND id=$3 AND version=$6 AND status='pending'"
    " RETURNING " + _FIELDS
)


async def require_research_run(
    conn: Connection,
    ctx: TenantContext,
    bot_id: UUID,
    version: int,
    project: str,
    run_id: UUID,
    epoch: int,
    now: datetime,
    *,
    conversation_id: UUID | None = None,
) -> UUID:
    """Lock the active project and task and return the actual task bound to this lease."""
    task_id = await conn.fetchval(
        _LIVE, ctx.user_id, bot_id, version, project, run_id, epoch, now, conversation_id
    )
    if not isinstance(task_id, UUID):
        raise CandidateNotFound
    return task_id


def _candidate(row: asyncpg.Record) -> Candidate:
    values = dict(row)
    if isinstance(values["proposal"], str):
        values["proposal"] = json.loads(values["proposal"])
    return Candidate(**values)


class PostgresCandidateStore(ResearchChanges):
    @tenant_query
    async def propose(
        self,
        ctx: TenantContext,
        draft: Candidate,
        *,
        lease_epoch: int,
        bot_version: int,
        work: UnitOfWork | None = None,
    ) -> Candidate:
        check_candidate(ctx, draft)
        proposal = deepcopy(draft.proposal)
        fingerprint = operation_fingerprint(proposal)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            # A stale model completion cannot write after cancellation, a lease
            # hand-off, project archival or removal of the bot's project access.
            task_id = await require_research_run(
                conn,
                ctx,
                draft.bot_id,
                bot_version,
                draft.scope_id,
                draft.run_id,
                lease_epoch,
                draft.created_at,
            )
            try:
                row = await conn.fetchrow(
                    _INSERT,
                    ctx.user_id,
                    draft.id,
                    draft.scope_id,
                    draft.bot_id,
                    draft.run_id,
                    draft.tool,
                    proposal,
                    fingerprint,
                    draft.created_at,
                )
            except asyncpg.CheckViolationError:
                raise InvalidCandidate("proposal") from None
            if row is None:
                prior = await conn.fetchrow(
                    _REPEAT,
                    ctx.user_id,
                    draft.scope_id,
                    draft.run_id,
                    draft.tool,
                    fingerprint,
                    draft.bot_id,
                )
                if prior is None:
                    raise CandidateConflict
                return _candidate(prior)
            await audit_change(
                self._db, conn, ctx, "research.candidate.propose", draft.id, draft.scope_id
            )
            await self._changed(ctx, unit, draft.scope_id, "research.candidate.changed", draft.id)
            if draft.tool == DOC_DRAFT:
                await arrived(
                    self._db,
                    unit,
                    task_id,
                    draft.id,
                    draft.created_at,
                    title=str(proposal.get("name", "")),
                )
            return _candidate(row)

    @tenant_query
    async def candidates(
        self, ctx: TenantContext, scope_id: str, status: CandidateStatus | None = None
    ) -> list[Candidate]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                _candidate(row) for row in await conn.fetch(_LIST, ctx.user_id, scope_id, status)
            ]

    @tenant_query
    async def get(self, ctx: TenantContext, scope_id: str, candidate_id: UUID) -> Candidate:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, scope_id, candidate_id)
        if row is None:
            raise CandidateNotFound
        return _candidate(row)

    @tenant_query
    async def decide(
        self,
        ctx: TenantContext,
        scope_id: str,
        candidate_id: UUID,
        status: CandidateDecision,
        expected: int,
        now: datetime,
        *,
        auto: bool = False,
        work: UnitOfWork | None = None,
    ) -> Candidate:
        if status not in ("accepted", "rejected") or auto and status != "accepted":
            raise InvalidCandidate("status")
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(
                _DECIDE, ctx.user_id, scope_id, candidate_id, status, now, expected, auto
            )
            if row is None:
                if not await conn.fetchrow(_GET, ctx.user_id, scope_id, candidate_id):
                    raise CandidateNotFound
                raise CandidateConflict
            action = (
                "research.candidate.accept" if status == "accepted" else "research.candidate.reject"
            )
            await audit_change(
                self._db,
                conn,
                ctx,
                action,
                candidate_id,
                scope_id,
                before=expected,
                after=row["version"],
            )
            await self._changed(ctx, unit, scope_id, "research.candidate.changed", candidate_id)
            return _candidate(row)
