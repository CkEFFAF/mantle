"""In-memory candidate contract for tool permission and user review tests."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .device_access_protocol import operation_fingerprint
from .protocol import UnitOfWork
from .research_candidates_protocol import (
    Candidate,
    CandidateConflict,
    CandidateDecision,
    CandidateNotFound,
    CandidateStatus,
    InvalidCandidate,
    check_candidate,
)


class InMemoryCandidateStore:
    def __init__(self) -> None:
        self._active: dict[tuple[UUID, UUID], tuple[str, UUID, int, int, datetime | None]] = {}
        self._candidates: dict[tuple[UUID, UUID], Candidate] = {}
        self._keys: dict[tuple[UUID, str, UUID, str, str], UUID] = {}

    def activate(
        self,
        ctx: TenantContext,
        scope_id: str,
        bot_id: UUID,
        run_id: UUID,
        lease_epoch: int,
        bot_version: int,
        lease_expires_at: datetime | None = None,
    ) -> None:
        self._active[(ctx.user_id, run_id)] = (
            scope_id,
            bot_id,
            lease_epoch,
            bot_version,
            lease_expires_at,
        )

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
        active = self._active.get((ctx.user_id, draft.run_id))
        if (
            active is None
            or active[:4] != (draft.scope_id, draft.bot_id, lease_epoch, bot_version)
            or (active[4] is not None and active[4] <= draft.created_at)
        ):
            raise CandidateNotFound
        key = (
            ctx.user_id,
            draft.scope_id,
            draft.run_id,
            draft.tool,
            operation_fingerprint(draft.proposal),
        )
        if key in self._keys:
            current = await self.get(ctx, draft.scope_id, self._keys[key])
            if current.bot_id != draft.bot_id:
                raise CandidateConflict
            return current
        if (ctx.user_id, draft.id) in self._candidates:
            raise CandidateConflict
        self._keys[key] = draft.id
        self._candidates[(ctx.user_id, draft.id)] = deepcopy(draft)
        return deepcopy(draft)

    async def candidates(
        self, ctx: TenantContext, scope_id: str, status: CandidateStatus | None = None
    ) -> list[Candidate]:
        rows = [
            c
            for (owner, _), c in self._candidates.items()
            if owner == ctx.user_id
            and c.scope_id == scope_id
            and (status is None or c.status == status)
        ]
        return deepcopy(sorted(rows, key=lambda c: (c.created_at, c.id), reverse=True)[:100])

    async def get(self, ctx: TenantContext, scope_id: str, candidate_id: UUID) -> Candidate:
        row = self._candidates.get((ctx.user_id, candidate_id))
        if row is None or row.scope_id != scope_id:
            raise CandidateNotFound
        return deepcopy(row)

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
        current = await self.get(ctx, scope_id, candidate_id)
        if current.version != expected or current.status != "pending":
            raise CandidateConflict
        updated = replace(current, version=expected + 1, status=status, decided_at=now, auto=auto)
        self._candidates[(ctx.user_id, candidate_id)] = updated
        return deepcopy(updated)
