"""Write W-08 metadata on the connection that performed the memory operation."""

import logging
from collections.abc import Iterable
from contextlib import nullcontext
from datetime import datetime
from itertools import batched
from typing import Literal
from uuid import UUID

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

from .database import CONNECTION_ERRORS, Connection, Database
from .memory_access_log import append_access_entry
from .memory_access_log_protocol import (
    MAX_MEMORY_IDS,
    AccessActor,
    AccessContext,
    AccessDecision,
    AccessEntry,
    AccessForbidden,
    AccessOp,
    AccessReason,
)
from .memory_protocol import MemoryNotFound
from .protocol import Owner

_LOGGER = logging.getLogger(__name__)
_LOG_IDS = UUID7Source()


class AccessLogUnavailable(RuntimeError):
    """A required audit could not be persisted. Abort the operation."""


async def record_access(
    conn: Connection,
    ctx: TenantContext,
    at: datetime,
    op: AccessOp,
    memory_ids: tuple[UUID, ...] = (),
    *,
    owner: Owner | None = None,
    scope: str | None = None,
    bot_id: UUID | None = None,
    run_id: UUID | None = None,
    token_id: UUID | None = None,
    system: bool = False,
    decision: AccessDecision = "allow",
    reason: AccessReason | None = None,
    ids: IdSource = _LOG_IDS,
) -> None:
    target = owner or Owner.user(ctx.user_id)
    if target.kind == "global":
        return
    if system:
        actor = AccessActor("system", UUID(int=0), ctx.user_id)
    elif token_id is not None:
        actor = AccessActor("token", token_id, ctx.user_id)
    elif bot_id is not None and bot_id.int != 0:
        actor = AccessActor("member_bot" if target.kind == "group" else "bot", bot_id, ctx.user_id)
    else:
        actor = AccessActor("user", ctx.user_id)
    # Personal run IDs do not belong in another tenant's audit history.
    context = AccessContext("run", run_id) if run_id and target.kind == "user" else None
    for batch in batched(memory_ids, MAX_MEMORY_IDS) if memory_ids else ((),):
        entry = AccessEntry(
            ids(),
            target,
            at,
            actor,
            op,
            batch,
            scope,
            context,
            decision,
            "sensitive_requires_approval"
            if decision == "ask" and op == "reveal_sensitive"
            else reason,
        )
        try:
            await append_access_entry(conn, entry)
        except AccessForbidden:
            if target.kind == "group":
                # A revoked group membership is not an optional logging outage.
                raise MemoryNotFound from None
            raise AccessLogUnavailable from None
        except CONNECTION_ERRORS:
            raise AccessLogUnavailable from None


type AccessHit = tuple[Owner, UUID, str, bool]


async def record_reads(
    database: Database,
    conn: Connection,
    ctx: TenantContext,
    at: datetime,
    hits: Iterable[AccessHit],
    *,
    op: Literal["read", "recall"] = "read",
    reason: AccessReason | None = None,
    bot_id: UUID | None = None,
    run_id: UUID | None = None,
    token_id: UUID | None = None,
) -> None:
    """Keep IDs with their owner. Only non-sensitive recall may survive a lost audit."""
    groups: dict[Owner, list[AccessHit]] = {}
    for hit in hits:
        groups.setdefault(hit[0], []).append(hit)
    if op == "recall" and not groups:
        groups[Owner.user(ctx.user_id)] = []
    for owner, rows in groups.items():
        scopes = {row[2] for row in rows}
        scope = next(iter(scopes)) if len(scopes) == 1 else None
        optional = op == "recall" and not any(row[3] for row in rows)
        try:
            # A failing INSERT would otherwise poison the whole caller transaction.
            async with conn.transaction() if optional else nullcontext():
                await record_access(
                    conn,
                    ctx,
                    at,
                    op,
                    tuple(row[1] for row in rows),
                    owner=owner,
                    scope=scope,
                    bot_id=bot_id,
                    run_id=run_id,
                    token_id=token_id,
                    reason=reason,
                )
        except (AccessLogUnavailable, MemoryNotFound) as exc:
            if not optional:
                raise
            if isinstance(exc, MemoryNotFound):
                # Recheck after rollback. A permission outage is not a revocation.
                if owner.id not in ctx.group_ids or not await conn.fetchval(
                    "SELECT public.mantle_memory_space_role($1)", owner.id
                ):
                    raise
            if database.audit_failure is not None:
                database.audit_failure()
            _LOGGER.warning("Ordinary memory recall audit unavailable")
