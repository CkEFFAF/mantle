from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.gateway.app import create_app
from mantle.gateway.authentication import resolve_principal
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import memory_audit
from mantle.substrate.event_types import EventValidationError, validate_event_payload
from mantle.substrate.memory_audit import MemoryAuditEntry, PostgresMemoryAudit
from mantle.substrate.memory_policy import MemoryPolicy, PostgresMemoryPolicyStore

_PATH = "/v1/memory/audit"
_USER = UUID(int=100)


async def test_memory_audit_requires_browser_session(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(readiness=FakeReadiness())
    memory_audit.configure(app, FakeClock(), lambda: UUID(int=1))
    load = AsyncMock()
    monkeypatch.setattr(memory_audit, "identity_database", load)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(_PATH)).status_code == 401
        pat = _issue_principal(kind=PrincipalKind.PAT, user_id=_USER, token_id=UUID(int=101))
        app.dependency_overrides[resolve_principal] = FakeAuth(pat).resolve_principal
        assert (await client.get(_PATH)).status_code == 401
    load.assert_not_awaited()


async def test_memory_audit_is_private_and_validates_pagination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FakeClock()
    app = create_app(readiness=FakeReadiness())
    memory_audit.configure(app, clock, lambda: UUID(int=1))
    session = _issue_principal(kind=PrincipalKind.SESSION, user_id=_USER, session_id=UUID(int=101))
    app.dependency_overrides[resolve_principal] = FakeAuth(session).resolve_principal
    row = MemoryAuditEntry(
        id="event:42",
        occurred_at=clock.now(),
        actor_kind="user",
        actor_id=_USER,
        actor_via="session",
        action="read",
        outcome="allowed",
        memory_id=UUID(int=102),
        scope_id=f"user:{_USER}",
        run_id=None,
        category=None,
        approval_id=None,
        count=1,
        reason=None,
        source="event",
    )
    monkeypatch.setattr(memory_audit, "identity_database", AsyncMock(return_value=object()))
    policy = MemoryPolicy(
        automatic_extraction=True,
        maintenance_hour=3,
        decay_observations=True,
        audit_retention_days=365,
        version=1,
    )
    monkeypatch.setattr(PostgresMemoryPolicyStore, "get", AsyncMock(return_value=policy))
    page = AsyncMock(side_effect=[([row, row], None), ([], None)])
    monkeypatch.setattr(PostgresMemoryAudit, "page", page)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(_PATH, params={"cursor": "not-a-cursor"})).status_code == 422
        assert (await client.get(_PATH, params={"limit": 101})).status_code == 422
        assert (await client.get(_PATH, params={"filter": "unknown"})).status_code == 422
        assert (await client.get(_PATH, params={"scope": "user:whoever"})).status_code == 422
        reply = await client.get(
            _PATH,
            params={"limit": 1, "filter": "shared", "scope": f"user:{_USER}"},
            headers={"X-User-ID": str(UUID(int=2))},
        )
        assert reply.status_code == 200
        assert reply.headers["cache-control"] == "private, no-store"
        data = reply.json()
        assert [item["id"] for item in data["items"]] == [row.id]
        reply = await client.get(_PATH, params={"cursor": data["next_cursor"]})
        assert reply.status_code == 200
        assert reply.json() == {
            "items": [],
            "next_cursor": None,
            "summary": None,
            "retention_days": 365,
            "trace_retention_days": 30,
        }
    page.assert_any_await(
        session.tenant(),
        clock.now(),
        None,
        2,
        retention_days=365,
        audit_filter="shared",
        scope_id=f"user:{_USER}",
    )
    page.assert_any_await(
        session.tenant(),
        clock.now(),
        (clock.now(), row.id),
        41,
        retention_days=365,
        audit_filter="all",
        scope_id=None,
    )


def test_memory_access_events_accept_fixed_metadata_only() -> None:
    assert validate_event_payload(
        "memory.access_checked", {"outcome": "denied", "category": "health"}
    ) == {"outcome": "denied", "category": "health"}
    with pytest.raises(EventValidationError):
        validate_event_payload(
            "memory.access_checked", {"outcome": "allowed", "category": "custom"}
        )
    with pytest.raises(EventValidationError):
        validate_event_payload("memory.read", {"outcome": "allowed", "excerpt": "private sentence"})
