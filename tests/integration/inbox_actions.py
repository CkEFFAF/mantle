"""Exercise the action route against live device and memory fixtures."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

from httpx2 import ASGITransport, AsyncClient, Response

from mantle.auth.principal import _issue_principal
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.authentication import resolve_principal
from mantle.substrate.database import Database


async def read_action(db: Database, clock: Clock, ctx: TenantContext, key: UUID) -> Response:
    # The store fixtures have synthetic owners. The HTTP and WS contract tests
    # exercise login and bearer authentication separately with real sessions.
    app = create_app(Settings(features=frozenset({"m1", "m2", "m3", "m4"})))
    app.state.inbox_clock = clock
    app.state.databases = SimpleNamespace(get=AsyncMock(return_value=db))
    app.dependency_overrides[resolve_principal] = lambda: _issue_principal(
        kind=PrincipalKind.SESSION, user_id=ctx.user_id, session_id=UUID(int=701)
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        return await client.get(f"/v1/notifications/{key}/action")
