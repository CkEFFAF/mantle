from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.context.memory_audit import MemoryAccessAudit
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.authentication import resolve_principal
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import memory_audit
from mantle.substrate.memory_access_log_fakes import InMemoryMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import (
    AccessActor,
    AccessContext,
    AccessEntry,
    AccessFilter,
    AccessForbidden,
)
from mantle.substrate.protocol import Owner, UnitOfWork

_PATH = "/v1/memory/audit"
_USER = UUID(int=281)
_OTHER = UUID(int=282)
_BOT = UUID(int=283)
_MEMORY = UUID(int=284)
_RUN = UUID(int=285)


def _entry(clock: FakeClock, number: int, *, age: timedelta = timedelta()) -> AccessEntry:
    return AccessEntry(
        UUID(int=number),
        Owner.user(_USER),
        clock.now() - age,
        AccessActor("bot", _BOT, _USER),
        "read",
        (_MEMORY,),
        f"user:{_USER}",
        AccessContext("run", _RUN),
        "approved_once",
    )


async def test_access_audit_filters_pages_exports_and_respects_retention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = count(600)
    clock = FakeClock()
    store = InMemoryMemoryAccessLog()
    tenant = TenantContext(_USER)
    app = create_app(readiness=FakeReadiness())
    memory_audit.configure(app, clock, lambda: UUID(int=next(ids)))
    db = SimpleNamespace(unit_of_work=store.unit_of_work)
    monkeypatch.setattr(memory_audit, "identity_database", AsyncMock(return_value=db))
    monkeypatch.setattr(memory_audit, "PostgresMemoryAccessLog", lambda db: store)
    older, newer = _entry(clock, 500, age=timedelta(seconds=1)), _entry(clock, 501)
    for row in (older, newer, _entry(clock, 502, age=timedelta(days=181))):
        await store.append(tenant, row)
    await store.append(
        tenant,
        AccessEntry(
            UUID(int=504), Owner.user(_USER), clock.now(), AccessActor("user", _USER), "edit"
        ),
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(_PATH, params={"view": "access"})).status_code == 401
        pat = _issue_principal(kind=PrincipalKind.PAT, user_id=_USER, token_id=UUID(int=1))
        app.dependency_overrides[resolve_principal] = FakeAuth(pat).resolve_principal
        assert (await client.get(_PATH, params={"format": "csv"})).status_code == 401
        session = _issue_principal(
            kind=PrincipalKind.SESSION, user_id=_USER, session_id=UUID(int=2)
        )
        app.dependency_overrides[resolve_principal] = FakeAuth(session).resolve_principal
        for params in (
            {"op": "invalid"},
            {"actor": "invalid"},
            {"from": "2026-01-01T00:00:00"},
            {"from": "2026-02-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
            {"view": "access", "filter": "denied"},
            {"view": "access", "cursor": "2026-01-01T00:00:00Z|event:4"},
            {"space": "invalid"},
            {"format": "xlsx"},
        ):
            response = await client.get(_PATH, params=params)
            assert response.status_code == 422, response.text
        for space in (f"user:{_OTHER}", f"group:{_OTHER}"):
            response = await client.get(_PATH, params={"space": space, "format": "csv"})
            assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"

        params = {"actor": str(_BOT), "op": "read", "memory_id": str(_MEMORY), "limit": "1"}
        reply = await client.get(_PATH, params=params)
        assert reply.status_code == 200 and reply.headers["cache-control"] == "private, no-store"
        first = reply.json()
        assert first["retention_days"] == 180
        (item,) = first["items"]
        assert item["actor"]["id"] == str(_BOT) and item["memory_ids"] == [str(_MEMORY)]
        assert item["context"] == {"kind": "run", "id": str(_RUN)}
        assert item["id"] == str(newer.id)
        assert first["next_cursor"]
        second = (await client.get(_PATH, params={**params, "cursor": first["next_cursor"]})).json()
        assert [row["id"] for row in second["items"]] == [str(older.id)]
        assert second["next_cursor"] is None

        filtered = await client.get(
            _PATH,
            params={"actor": str(_USER), "from": older.at.isoformat(), "to": newer.at.isoformat()},
        )
        assert [row["id"] for row in filtered.json()["items"]] == [str(older.id)]
        csv = await client.get(_PATH, params={**params, "format": "csv"})
        assert csv.status_code == 200
        assert csv.headers["content-type"].startswith("text/csv")
        assert csv.headers["cache-control"] == "private, no-store"
        assert (
            csv.headers["content-disposition"] == 'attachment; filename="mantle-memory-audit.csv"'
        )
        assert csv.headers["x-mantle-next-cursor"] == first["next_cursor"]
        assert csv.text.splitlines() == [
            "id,at,op,decision",
            f"{newer.id},{newer.at.isoformat()},read,approved_once",
        ]
        monkeypatch.setattr(store, "append", AsyncMock(side_effect=AccessForbidden))
        failed = await client.get(
            _PATH, params={**params, "format": "csv", "cursor": first["next_cursor"]}
        )
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "service_unavailable"
    (receipt,) = await store.page(tenant, AccessFilter(op="export"))
    assert receipt.actor == AccessActor("user", _USER)
    assert receipt.memory_ids == () and receipt.reason == "audit_export"


async def test_export_receipt_rolls_back_when_commit_fails() -> None:
    clock = FakeClock()
    tenant = TenantContext(_USER)
    store = InMemoryMemoryAccessLog()
    entered = False

    @asynccontextmanager
    async def transaction(ctx: TenantContext) -> AsyncIterator[UnitOfWork]:
        nonlocal entered
        async with store.unit_of_work(ctx) as work:
            yield work
            entered = True
            raise TimeoutError

    service = MemoryAccessAudit(store, transaction, clock, lambda: UUID(int=601))
    with pytest.raises(TimeoutError):
        await service.export(tenant, AccessFilter(), None, 1)
    assert entered and await store.page(tenant, AccessFilter(op="export")) == []
