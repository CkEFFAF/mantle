"""A browser-owned copy goes through the real PostgreSQL skill dependency."""

from contextlib import suppress
from unittest.mock import AsyncMock

import pytest
from httpx2 import ASGITransport, AsyncClient
from research_fixtures import uid
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.principal import PrincipalKind
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import skills
from mantle.substrate.database import Database
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.skills_protocol import SkillNotFound


@pytest.mark.integration
async def test_private_copy_through_postgres(
    task_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(Settings(features=frozenset({"m1", "m2"})), readiness=FakeReadiness())
    key = uid(2691)
    app.state.skill_ids = lambda: key
    monkeypatch.setattr(skills, "identity_database", AsyncMock(return_value=task_db))

    def session(ctx: TenantContext) -> None:
        user = _issue_principal(
            kind=PrincipalKind.SESSION, user_id=ctx.user_id, session_id=uid(2690)
        )
        app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            user
        ).resolve_principal

    base = "/v1/skills"
    path = f"{base}/{key}"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            session(ALICE)
            result = await client.post(base + "/mantle-learning/copy", json={"name": "study-notes"})
            assert result.status_code == 201 and result.json()["id"] == str(key)
            edit = await client.patch(path, json={"version": 1, "body": "Private notes"})
            assert edit.status_code == 200 and edit.json()["version"] == 2
            session(BOB)
            assert (await client.get(path)).status_code == 404
            assert (await client.post(path + "/copy", json={"name": "x"})).status_code == 404
            assert (await client.delete(path + "?version=2")).status_code == 404
            session(ALICE)
            assert (await client.get(path)).json()["body"] == "Private notes"
            assert (await client.delete(path + "?version=2")).status_code == 204
            assert (await client.get(path)).status_code == 404
    finally:
        with suppress(SkillNotFound):
            store = PostgresSkillStore(task_db)
            row = await store.get(ALICE, key)
            await store.delete(ALICE, key, row.version)
