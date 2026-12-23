"""In-memory folder grants and approvals."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.tasks_protocol import Run

from .bots_protocol import BotChanges, BotStore
from .device_access_protocol import (
    AGENT_PERMISSION,
    AccessNotFound,
    Approval,
    ApprovalDraft,
    ApprovalStatus,
    ApprovalUse,
    FolderGrant,
    OpClass,
    covers,
    device_root,
    filesystem,
)
from .protocol import UnitOfWork

type Owns = Callable[[TenantContext, UUID], bool]
"""Whether the caller owns a device or a bot with this id."""


class InMemoryDeviceAccessStore:
    def __init__(self, owns: Owns, bots: BotStore | None = None) -> None:
        self._bots = bots
        self._owns = owns
        self._invocations: dict[UUID, JsonObject] = {}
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
            if approval and approval.explicit and found.approval_id is None:
                continue
            if found.approval_id is not None:
                issued = await self.get(ctx, found.approval_id)
                if (
                    issued is None
                    or issued.status != "approved"
                    or approval is None
                    or (approval.explicit and issued.review is None)
                    or (
                        issued.review is not None
                        and (
                            approval.at is None
                            or issued.review.expires_at <= approval.at
                            or issued.run_id != approval.run_id
                        )
                    )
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
            return device_root(found.root, path, op_class)
        bot = await self._bots.get(ctx, bot_id) if self._bots else None
        if (
            bot is not None
            and bot.status == "active"
            and bot.permission_mode.get("preset") == "full_trust"
            and not (approval and approval.explicit)
            and self._owns(ctx, device_id)
        ):
            return filesystem(path)
        return None

    async def request(self, ctx: TenantContext, draft: ApprovalDraft, now: datetime) -> Approval:
        if (draft.device_id is not None and not self._owns(ctx, draft.device_id)) or not self._owns(
            ctx, draft.bot_id
        ):
            raise AccessNotFound
        approval = Approval(
            draft.id, draft.device_id, draft.bot_id, draft.task_id, draft.run_id, draft.op,
            draft.op_class, draft.path, dict(draft.detail), "pending", False, None, now, None, draft.review,
        )  # fmt: skip
        if draft.invocation is not None:
            self._invocations[draft.id] = draft.invocation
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
        *,
        via_reply: bool = False,
        reply_message: UUID | None = None,
    ) -> Approval:
        current = await self.get(ctx, approval_id)
        if current is None or current.status != "pending" or (via_reply and remember):
            raise AccessNotFound
        if remember and current.op == AGENT_PERMISSION:
            raise AccessNotFound
        if reply_message is not None and (not via_reply or current.message_id != reply_message):
            raise AccessNotFound
        if current.review is not None:
            if current.review.expires_at <= now:
                raise AccessNotFound
            if remember:
                if not approve or self._bots is None:
                    raise AccessNotFound
                bot = await self._bots.get(ctx, current.bot_id)
                if bot is None or bot.version != current.review.action.get("bot_version"):
                    raise AccessNotFound
                mode = current.review.remember(bot.permission_mode)
                await self._bots.update(
                    ctx, bot.id, BotChanges(permission_mode=mode), bot.version, now
                )
        decided = replace(
            current,
            decided_via="reply" if via_reply else "ui",
            status="approved" if approve else "denied",
            remember=remember,
            decided_at=now,
        )
        if not approve:
            self._invocations.pop(approval_id, None)
        self._approvals[approval_id] = (ctx.user_id, decided)
        if (
            approve
            and decided.device_id is not None
            and decided.op_class != "permission"
            and decided.op != AGENT_PERMISSION
        ):
            standing = remember and decided.review is None
            grant = FolderGrant(
                grant_id, decided.device_id, decided.path, decided.op_class, decided.bot_id,
                None if standing else 1, now, None if standing else decided.id,
            )  # fmt: skip
            self._grants[grant_id] = (ctx.user_id, grant)
        return decided

    async def agent_request(
        self, ctx: TenantContext, run_id: UUID, request: str
    ) -> Approval | None:
        found = [
            a
            for owner, a in self._approvals.values()
            if owner == ctx.user_id
            and a.run_id == run_id
            and a.op == AGENT_PERMISSION
            and a.detail.get("request") == request
        ]
        return max(found, key=lambda a: (a.created_at, a.id)) if found else None

    async def close_agent_requests(
        self, ctx: TenantContext, run_id: UUID, now: datetime, *, request: str | None = None
    ) -> list[Approval]:
        closed: list[Approval] = []
        for approval_id, (owner, a) in list(self._approvals.items()):
            if (
                owner == ctx.user_id
                and a.run_id == run_id
                and a.op == AGENT_PERMISSION
                and a.status == "pending"
                and (request is None or a.detail.get("request") == request)
            ):
                done = replace(a, status="cancelled", decided_at=now, decided_via="rule")
                self._approvals[approval_id] = (owner, done)
                closed.append(done)
        return closed

    async def take_invocation(
        self, ctx: TenantContext, run: Run, approval_id: UUID, now: datetime
    ) -> JsonObject | None:
        approval = await self.get(ctx, approval_id)
        if (
            approval is None
            or approval.review is None
            or approval.status != "approved"
            or approval.review.expires_at <= now
            or approval.consumed_at is not None
            or (approval.run_id, approval.task_id, approval.bot_id)
            != (run.id, run.task_id, run.bot_id)
        ):
            return None
        return self._invocations.pop(approval_id, None)

    async def consume_review(self, ctx: TenantContext, bot_id: UUID, use: ApprovalUse) -> bool:
        if use.op != "tool.execute" or use.run_id is None or use.at is None:
            return False
        for owner, item in reversed(self._approvals.values()):
            if (
                owner == ctx.user_id
                and item.bot_id == bot_id
                and item.task_id == use.task_id
                and item.run_id == use.run_id
                and item.op_class == "permission"
                and item.review is not None
                and item.review.expires_at > use.at
                and item.consumed_at is None
                and item.status == "approved"
                and item.detail.get("fingerprint") == use.fingerprint
            ):
                self._approvals[item.id] = (owner, replace(item, consumed_at=use.at))
                return True
        return False

    async def expire(self, ctx: TenantContext, approval_id: UUID, now: datetime) -> Approval | None:
        current = await self.get(ctx, approval_id)
        if (
            current is not None
            and current.status == "pending"
            and current.review
            and current.review.expires_at <= now
        ):
            self._invocations.pop(approval_id, None)
            current = replace(current, status="expired", decided_at=now, decided_via="rule")
            self._approvals[approval_id] = (ctx.user_id, current)
        return current

    async def withdraw(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Approval | None:
        current = await self.get(ctx, approval_id)
        if current is None or current.status != "pending":
            return None
        self._invocations.pop(approval_id, None)
        closed = replace(current, status="cancelled", decided_at=now, decided_via="rule")
        self._approvals[approval_id] = (ctx.user_id, closed)
        return closed
