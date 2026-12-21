"""A browser can simulate Bot recall but cannot impersonate an active run."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.memory_grants_protocol import Decision, MemoryGrantStore
from mantle.substrate.memory_protocol import (
    InvalidMemory,
    MemoryForbidden,
    MemoryNotFound,
    RecallQuery,
)

from .protocol import KnowledgeBoundary


def bounded_recall(query: RecallQuery, boundary: KnowledgeBoundary) -> RecallQuery:
    if not all(boundary.allows_default_memory(scope) for scope in query.scopes):
        raise MemoryNotFound
    # A personal prefix with descendants would reach every Bot and project.
    if query.descendants and f"user:{boundary.user_id}" in query.scopes:
        return replace(query, descendants=False)
    return query


async def decide_sensitive(
    store: MemoryGrantStore,
    ctx: TenantContext,
    memory_id: UUID,
    bot_id: UUID,
    decision: Decision,
    now: datetime,
    *,
    stepped: bool,
    run_id: UUID | None = None,
    version: int | None = None,
) -> None:
    if decision == "always" and not stepped:
        raise MemoryForbidden
    if decision == "revoke" and run_id is not None:
        raise InvalidMemory
    await store.decide(ctx, memory_id, bot_id, decision, now, run_id=run_id, version=version)
