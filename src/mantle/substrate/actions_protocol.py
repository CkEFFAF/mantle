"""Owner-only activity summaries. Inverses stay inside the write transaction."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type ActorKind = Literal["user", "bot", "writer", "sdk", "rule", "system"]
type Cursor = tuple[datetime, UUID]


class Action(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: UUID
    scope_id: str
    target_owner_id: UUID
    action: str
    target_id: UUID
    actor: ActorKind
    actor_id: UUID | None = None
    run_id: UUID | None = None
    before_version: int
    after_version: int
    undoable: bool
    sensitive: bool = False
    created_at: datetime
    undone_at: datetime | None = None


class ActionMissing(Exception):
    """Unknown or no longer accessible."""


class ActionUnavailable(Exception):
    """Irreversible, already undone or no longer restorable."""


class ActionConflict(Exception):
    def __init__(self, expected: int, current: int | None = None) -> None:
        self.expected = expected
        self.current = current


type Apply = Callable[[Action, JsonObject, UnitOfWork], Awaitable[None]]


def validate(ctx: TenantContext, action: Action, inverse: JsonObject | None) -> None:
    if action.target_owner_id not in (ctx.user_id, *ctx.group_write_ids):
        raise ActionMissing
    if action.undone_at is not None or action.undoable != (inverse is not None):
        raise ActionUnavailable


class ActionStore(Protocol):
    async def add(
        self,
        ctx: TenantContext,
        action: Action,
        inverse: JsonObject | None,
        *,
        work: UnitOfWork | None = None,
    ) -> None: ...

    async def page(
        self,
        ctx: TenantContext,
        *,
        scope: str | None,
        actor: ActorKind | None,
        before: Cursor | None,
        limit: int,
        research_only: bool = False,
    ) -> list[Action]: ...

    async def undo(
        self,
        ctx: TenantContext,
        key: UUID,
        at: datetime,
        apply: Apply,
        *,
        work: UnitOfWork | None = None,
    ) -> None: ...
