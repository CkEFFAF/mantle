"""Research mutations participate in the same transaction as the activity log."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .actions import record_action
from .actions_protocol import ActorKind
from .database import Connection, Database

_actor: ContextVar[tuple[Clock, ActorKind, UUID | None] | None] = ContextVar(
    "research_actor", default=None
)


@contextmanager
def research_actor(clock: Clock, actor: ActorKind, actor_id: UUID | None = None) -> Iterator[None]:
    token = _actor.set((clock, actor, actor_id))
    try:
        yield
    finally:
        _actor.reset(token)


async def audit_change(
    db: Database,
    conn: Connection,
    ctx: TenantContext,
    action: str,
    target: UUID,
    scope: str,
    *,
    before: int = 0,
    after: int = 1,
    inverse: JsonObject | None = None,
) -> None:
    current = _actor.get()
    if current is None or db.action_ids is None:
        return
    clock, kind, identity = current
    if kind in ("sdk", "user"):
        identity = ctx.user_id
    if (
        inverse is not None
        and ("outcome_note" in inverse or "private" in inverse)
        and db.action_keys is None
    ):
        inverse = None
    await record_action(
        db,
        conn,
        ctx,
        action,
        target,
        scope,
        clock.now(),
        before=before,
        after=after,
        inverse=inverse,
        actor=kind,
        bot_id=identity,
    )
