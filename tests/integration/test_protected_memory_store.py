from dataclasses import dataclass
from datetime import datetime
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import SecretBytes
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_audit import PostgresMemoryAudit, SensitiveCategory
from mantle.substrate.memory_protocol import RecallQuery
from mantle.substrate.protected_memory import (
    Decision,
    PageCursor,
    PostgresProtectedMemory,
    ProtectedAccess,
    ProtectedMemory,
    validate_content,
)
from mantle.substrate.scopes import PostgresScopeStore

KEYS = KeyRing(SecretBytes(b"s" * 32), {})


class InMemoryProtectedMemory:
    def __init__(self) -> None:
        self._rows: dict[tuple[UUID, UUID], tuple[ProtectedMemory, str]] = {}

    async def list(
        self, ctx: TenantContext, before: PageCursor | None, limit: int
    ) -> list[ProtectedMemory]:
        items = [
            item
            for (owner, _), (item, _) in self._rows.items()
            if owner == ctx.user_id and (before is None or (item.created_at, item.id) < before)
        ]
        return sorted(items, key=lambda item: (item.created_at, item.id), reverse=True)[:limit]

    async def create(
        self,
        ctx: TenantContext,
        ident: UUID,
        category: SensitiveCategory,
        content: str,
        now: datetime,
        request: UUID | None,
    ) -> ProtectedMemory:
        item = ProtectedMemory(ident, category, now)
        self._rows[ctx.user_id, ident] = (item, validate_content(content))
        return item

    async def access(
        self, ctx: TenantContext, ident: UUID, outcome: Decision, request: UUID | None
    ) -> ProtectedAccess | None:
        row = self._rows.get((ctx.user_id, ident))
        if row is None:
            return None
        item, content = row
        return ProtectedAccess(item, content if outcome == "approved" else None)

    async def forget(self, ctx: TenantContext, ident: UUID, request: UUID | None) -> bool:
        return self._rows.pop((ctx.user_id, ident), None) is not None


@dataclass(frozen=True, slots=True)
class Fixture:
    store: InMemoryProtectedMemory | PostgresProtectedMemory
    clock: FakeClock
    db: Database | None = None
    events: PostgresEventLog | None = None


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def fixture(request: pytest.FixtureRequest) -> Fixture:
    clock = FakeClock(SystemClock().now())
    if request.param == "fake":
        return Fixture(InMemoryProtectedMemory(), clock)
    db = request.getfixturevalue("group_db")
    events = PostgresEventLog(db, clock)
    return Fixture(PostgresProtectedMemory(db, events, KEYS), clock, db, events)


async def test_protected_memory_isolated_from_other_accounts_and_ordinary_recall(
    fixture: Fixture,
) -> None:
    now = fixture.clock.now()
    store, db, events = fixture.store, fixture.db, fixture.events
    me, stranger = TenantContext(OWNER), TenantContext(STRANGER)
    ident, request = UUID(int=56710), UUID(int=56711)
    secret = "protected test record"
    if db is not None and events is not None:
        await PostgresScopeStore(db, events).roots(me, now)

    item = await store.create(me, ident, "health", secret, now, request)
    try:
        assert (await store.list(me, None, 1)) == [item]
        assert await store.list(me, (item.created_at, item.id), 1) == []
        assert await store.list(stranger, None, 1) == []
        assert await store.access(stranger, ident, "approved", request) is None
        assert await store.access(stranger, ident, "rejected", request) is None
        assert not await store.forget(stranger, ident, request)
        if db is not None and events is not None:
            async with db.tenant_transaction(me) as conn:
                row = await conn.fetchrow(
                    "SELECT envelope FROM public.protected_memory_items WHERE id=$1", ident
                )
                assert row is not None and set(row["envelope"]) == {"kid", "sealed"}
                assert secret not in str(row["envelope"])

            regular = PostgresMemoryStore(db, events)
            personal = f"user:{OWNER}"
            assert await regular.get(me, ident) is None
            assert not await regular.recall(me, RecallQuery((personal,), secret), now)
            assert not any(row.id == ident for row in await regular.list_items(me, personal))

            failed_events = AsyncMock(spec=PostgresEventLog)
            failed_events.append.side_effect = RuntimeError("audit unavailable")
            broken = PostgresProtectedMemory(db, failed_events, KEYS)
            with pytest.raises(RuntimeError, match="audit unavailable"):
                await broken.access(me, ident, "approved", request)
            with pytest.raises(RuntimeError, match="audit unavailable"):
                await broken.forget(me, ident, request)
            assert await store.list(me, None, 1) == [item]

        challenged = await store.access(me, ident, "approval_required", request)
        assert challenged is not None and challenged.content is None
        refused = await store.access(me, ident, "rejected", request)
        assert refused is not None and refused.content is None
        approved = await store.access(me, ident, "approved", request)
        assert approved is not None and approved.content == secret
        assert secret not in repr(approved)
    finally:
        assert await store.forget(me, ident, request)

    assert await store.access(me, ident, "approved", request) is None
    assert not await store.forget(me, ident, request)
    assert not await store.list(me, None, 10)
    if db is None:
        return
    rows, summary = await PostgresMemoryAudit(db).page(me, now, None, 40)
    assert {row.action for row in rows if row.memory_id == ident} == {
        "protected_created",
        "protected_forgotten",
        "access",
    }
    assert {row.outcome for row in rows if row.memory_id == ident and row.action == "access"} == {
        "approval_required",
        "approved",
        "rejected",
    }
    assert all(row.protected for row in rows if row.memory_id == ident)
    assert summary is not None and summary.sensitive_reads == 2 and summary.sensitive_approved == 1
    assert secret not in str(rows)
