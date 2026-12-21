from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.context.memory_access import bounded_recall, decide_sensitive
from mantle.context.protocol import KnowledgeBoundary
from mantle.core.tenancy import TenantContext
from mantle.substrate.memory_grants_fakes import FakeMemoryGrantStore
from mantle.substrate.memory_protocol import (
    InvalidMemory,
    MemoryForbidden,
    MemoryNotFound,
    RecallQuery,
)

CTX = TenantContext(UUID(int=501))
ROOT = f"user:{CTX.user_id}"
BOT, ITEM, RUN = UUID(int=502), UUID(int=503), UUID(int=504)
NOW = datetime(2026, 12, 21, tzinfo=UTC)


def test_preview_cannot_widen_exact_root_or_workspace() -> None:
    own = f"{ROOT}/agent:coach"
    lab = f"{ROOT}/domain:research/project:hub"
    bound = KnowledgeBoundary(CTX.user_id, own, (lab,), memory_roots=(lab,))
    query = RecallQuery((ROOT,), "test", bot_id=BOT)
    assert not bounded_recall(query, bound).descendants
    allowed = RecallQuery((lab,), "test", bot_id=BOT)
    assert bounded_recall(allowed, bound) is allowed
    for scope in (own, f"{lab}2", f"{ROOT}/domain:learning"):
        with pytest.raises(MemoryNotFound):
            bounded_recall(RecallQuery((scope,), "test", bot_id=BOT), bound)


async def test_lasting_grants_require_stepup_and_revocation_is_not_run_scoped() -> None:
    store = FakeMemoryGrantStore({(CTX.user_id, ITEM, BOT): 1})
    with pytest.raises(MemoryForbidden):
        await decide_sensitive(store, CTX, ITEM, BOT, "always", NOW, stepped=False)
    assert not await store.grants(CTX, NOW)
    await decide_sensitive(store, CTX, ITEM, BOT, "always", NOW, stepped=True)
    with pytest.raises(InvalidMemory):
        await decide_sensitive(store, CTX, ITEM, BOT, "revoke", NOW, stepped=False, run_id=RUN)
    assert len(await store.grants(CTX, NOW)) == 1
    await decide_sensitive(store, CTX, ITEM, BOT, "revoke", NOW, stepped=False)
    assert not await store.grants(CTX, NOW)
