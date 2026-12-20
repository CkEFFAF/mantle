"""In-memory action history with the same ownership, ordering and single-use checks."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .actions_protocol import (
    Action,
    ActionMissing,
    ActionUnavailable,
    ActorKind,
    Apply,
    Cursor,
    validate,
)
from .protocol import UnitOfWork


@dataclass
class _Work:
    tenant: TenantContext


class FakeActionStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, UUID], tuple[Action, JsonObject | None]] = {}
        self.lock = asyncio.Lock()

    async def add(
        self,
        ctx: TenantContext,
        action: Action,
        inverse: JsonObject | None,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        validate(ctx, action, inverse)
        if (ctx.user_id, action.id) in self.rows:
            raise ActionUnavailable
        self.rows[ctx.user_id, action.id] = (action, deepcopy(inverse))

    async def page(
        self,
        ctx: TenantContext,
        *,
        scope: str | None,
        actor: ActorKind | None,
        before: Cursor | None,
        limit: int,
        research_only: bool = False,
    ) -> list[Action]:
        rows = [
            row
            for (user, _), (row, _) in self.rows.items()
            if user == ctx.user_id
            and row.target_owner_id in (ctx.user_id, *ctx.group_ids)
            and (scope is None or row.scope_id == scope or row.scope_id.startswith(scope + "/"))
            and (
                not research_only
                or (
                    row.action.startswith("research.")
                    and row.scope_id == scope
                    and row.target_owner_id == ctx.user_id
                )
            )
            and (actor is None or row.actor == actor)
            and (before is None or (row.created_at, row.id) < before)
        ]
        return sorted(rows, key=lambda row: (row.created_at, row.id), reverse=True)[:limit]

    async def undo(
        self,
        ctx: TenantContext,
        key: UUID,
        at: datetime,
        apply: Apply,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self.lock:
            found = self.rows.get((ctx.user_id, key))
            if found is None or found[0].target_owner_id not in (ctx.user_id, *ctx.group_write_ids):
                raise ActionMissing
            row, inverse = found
            if row.undone_at is not None or inverse is None:
                raise ActionUnavailable
            await apply(row, deepcopy(inverse), work or _Work(ctx))
            self.rows[ctx.user_id, key] = (row.model_copy(update={"undone_at": at}), inverse)
