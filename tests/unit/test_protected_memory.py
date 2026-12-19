from datetime import timedelta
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
from mantle.gateway.routes import protected_memory
from mantle.substrate.protected_memory import ProtectedAccess, ProtectedMemory, validate_content

MEMORY_ID = UUID(int=502)
USER_ID = UUID(int=503)
ROUTE = "/v1/memory/protected"
CONTENT = "private journal sentence"


@pytest.mark.parametrize("item", ["", " ", "写" * 3001, chr(0xD800)])
def test_protected_content_requires_bounded_unicode(item: str) -> None:
    with pytest.raises(ValueError):
        validate_content(item)


async def test_browser_approval_is_per_request_and_recent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FakeClock()
    app = create_app(readiness=FakeReadiness())
    protected_memory.configure(app, clock, lambda: MEMORY_ID)
    app.state.login_clock = clock
    item = ProtectedMemory(MEMORY_ID, "health", clock.now())
    store = AsyncMock()
    store.list.return_value = [item]
    store.create.return_value = item
    store.forget.return_value = True

    async def access(tenant, memory_id, outcome, request_id):
        assert tenant.user_id == USER_ID
        if memory_id != item.id:
            return None
        return ProtectedAccess(item, CONTENT if outcome == "approved" else None)

    store.access.side_effect = access
    monkeypatch.setattr(protected_memory, "_store", AsyncMock(return_value=store))
    path = f"{ROUTE}/{MEMORY_ID}/access"
    url = f"{ROUTE}/{MEMORY_ID}"

    def browser(recent: bool) -> None:
        principal = _issue_principal(
            kind=PrincipalKind.SESSION,
            user_id=USER_ID,
            session_id=UUID(int=505),
            step_up_at=clock.now() if recent else None,
        )
        app.dependency_overrides[resolve_principal] = FakeAuth(principal).resolve_principal

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(ROUTE)).status_code == 401
        token = _issue_principal(kind=PrincipalKind.PAT, user_id=USER_ID, token_id=UUID(int=504))
        app.dependency_overrides[resolve_principal] = FakeAuth(token).resolve_principal
        assert (await client.post(path, json={"decision": "approve"})).status_code == 401
        store.access.assert_not_awaited()

        browser(recent=False)
        listing = await client.get(ROUTE)
        assert listing.status_code == 200
        assert listing.headers["cache-control"] == "private, no-store"
        assert set(listing.json()["items"][0]) == {"id", "category", "created_at"}
        assert (await client.get(url)).status_code in (404, 405)
        assert (await client.post(path, json={"decision": "reject"})).status_code == 204
        challenge = await client.post(path, json={"decision": "approve"})
        assert (
            challenge.status_code == 401 and challenge.json()["error"]["code"] == "step_up_required"
        )
        assert CONTENT not in challenge.text
        assert (await client.delete(url)).status_code == 401
        new_memory = {"category": "health", "content": CONTENT}
        assert (await client.post(ROUTE, json=new_memory)).status_code == 401
        store.create.assert_not_awaited()

        browser(recent=True)
        created = await client.post(ROUTE, json=new_memory)
        assert created.status_code == 201 and created.json() == listing.json()["items"][0]
        assert CONTENT not in created.text
        assert (
            await client.post(ROUTE, json={**new_memory, "scope": "group:example"})
        ).status_code == 422
        reply = await client.post(path, json={"decision": "approve"})
        assert reply.status_code == 200 and reply.json()["content"] == CONTENT
        assert reply.headers["cache-control"] == "private, no-store"
        assert (await client.post(path, json={"decision": "approve"})).status_code == 200
        assert (await client.post(path, json={"decision": "invalid"})).status_code == 422
        assert (
            await client.post(f"{ROUTE}/{UUID(int=506)}/access", json={"decision": "approve"})
        ).status_code == 404
        assert (await client.delete(url)).status_code == 204

        clock.advance(timedelta(minutes=11))
        assert (await client.post(path, json={"decision": "approve"})).status_code == 401
        assert [call.args[2] for call in store.access.await_args_list] == [
            "rejected",
            "approval_required",
            "approved",
            "approved",
            "approved",
            "approval_required",
        ]
