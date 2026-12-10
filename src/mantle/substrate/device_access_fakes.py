"""In-memory folder grants and approvals."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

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

type Owns = Callable[[TenantContext, UUID], bool]
"""Whether the caller owns a device or a bot with this id."""


class InMemoryDeviceAccessStore:
    def __init__(self, owns: Owns) -> None:
        self._owns = owns
        self._grants: dict[UUID, tuple[UUID, FolderGrant]] = {}
        self._approvals: dict[UUID, tuple[UUID, Approval]] = {}

    async def grants(self, ctx: TenantContext, device_id: UUID) -> list[FolderGrant]:
        return sorted(
            (
                g
                for owner, g in self._grants.values()
                if owner == ctx.user_id and g.device_id == device_id
            ),
            key=lambda g: (g.root, str(g.id)),
        )

    async def grant(self, ctx: TenantContext, grant: FolderGrant) -> FolderGrant:
        if not self._owns(ctx, grant.device_id) or (
            grant.bot_id is not None and not self._owns(ctx, grant.bot_id)
        ):
            raise AccessNotFound
        self._grants[grant.id] = (ctx.user_id, grant)
        return grant

    async def revoke(self, ctx: TenantContext, grant_id: UUID) -> None:
        found = self._grants.get(grant_id)
        if found is None or found[0] != ctx.user_id:
            raise AccessNotFound
        del self._grants[grant_id]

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
        candidates = sorted(
            (
                g
                for owner, g in self._grants.values()
                if owner == ctx.user_id
                and g.device_id == device_id
                and g.op_class == op_class
                and g.bot_id in (None, bot_id)
                and (g.uses_left is None or g.uses_left > 0)
            ),
            key=lambda g: (g.uses_left is not None, g.created_at),
        )
        for found in candidates:
            if not covers(found.root, path):
                continue
            if found.approval_id is not None:
                issued = await self.get(ctx, found.approval_id)
                if (
                    issued is None
                    or issued.status != "approved"
                    or approval is None
                    or issued.task_id != approval.task_id
                    or issued.op != approval.op
                    or issued.path != path
                    or issued.detail.get("fingerprint") != approval.fingerprint
                ):
                    continue
            if consume and found.uses_left is not None:
                if found.uses_left <= 1:
                    del self._grants[found.id]
                else:
                    self._grants[found.id] = (
                        ctx.user_id,
                        replace(found, uses_left=found.uses_left - 1),
                    )
            return found.root
        return None

    async def request(self, ctx: TenantContext, draft: ApprovalDraft, now: datetime) -> Approval:
        if not self._owns(ctx, draft.device_id) or not self._owns(ctx, draft.bot_id):
            raise AccessNotFound
        approval = Approval(
            draft.id, draft.device_id, draft.bot_id, draft.task_id, draft.run_id, draft.op,
            draft.op_class, draft.path, dict(draft.detail), "pending", False, None, now, None,
        )  # fmt: skip
        self._approvals[draft.id] = (ctx.user_id, approval)
        return approval

    async def attach_message(self, ctx: TenantContext, approval_id: UUID, message_id: UUID) -> None:
        found = await self.get(ctx, approval_id)
        if found is not None:
            self._approvals[approval_id] = (ctx.user_id, replace(found, message_id=message_id))

    async def approvals(
        self, ctx: TenantContext, *, status: ApprovalStatus | None = "pending", limit: int = 50
    ) -> list[Approval]:
        found = [
            a
            for owner, a in self._approvals.values()
            if owner == ctx.user_id and (status is None or a.status == status)
        ]
        found.sort(key=lambda a: (a.created_at, a.id), reverse=True)
        return found[: max(1, min(limit, 200))]

    async def get(self, ctx: TenantContext, approval_id: UUID) -> Approval | None:
        found = self._approvals.get(approval_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    async def decide(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        approve: bool,
        remember: bool,
        grant_id: UUID,
        now: datetime,
    ) -> Approval:
        current = await self.get(ctx, approval_id)
        if current is None or current.status != "pending":
            raise AccessNotFound
        decided = replace(
            current,
            status="approved" if approve else "denied",
            remember=remember,
            decided_at=now,
        )
        self._approvals[approval_id] = (ctx.user_id, decided)
        if approve:
            grant = FolderGrant(
                grant_id, decided.device_id, decided.path, decided.op_class, decided.bot_id,
                None if remember else 1, now, None if remember else decided.id,
            )  # fmt: skip
            self._grants[grant_id] = (ctx.user_id, grant)
        return decided
