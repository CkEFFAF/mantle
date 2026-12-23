"""The W-08 browser route applies current shared-space access rules to both formats."""

from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from test_group_store import OWNER, STRANGER, USERS, VIEWER
from test_group_store import group_db as group_db

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.authentication import resolve_principal
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import memory_audit
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import AccessActor, AccessEntry, AccessFilter
from mantle.substrate.protocol import Owner

_PATH = "/v1/memory/audit"
_GROUP = UUID(int=51228)
_ACCESS = UUID(int=51229)
_VIEWER_BOT = UUID(int=51230)
_MEMORY = UUID(int=51231)
_VIEWER_ACCESS = UUID(int=51232)
_EXPORT = UUID(int=51233)


@pytest.mark.integration
async def test_access_audit_browser_group_visibility_and_export(
    group_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    groups = PostgresGroupStore(group_db, PostgresEventLog(group_db, clock))
    await groups.create(TenantContext(OWNER), _GROUP, "Audit test group", now)
    owner = TenantContext(OWNER, (_GROUP,), (_GROUP,))
    viewer = TenantContext(VIEWER, (_GROUP,))
    stranger = TenantContext(STRANGER)
    await groups.set_member(owner, _GROUP, USERS[VIEWER], "viewer", now)
    scope = f"group:{_GROUP}"
    ledger = PostgresMemoryAccessLog(group_db)
    await ledger.append(
        owner,
        AccessEntry(
            _ACCESS,
            Owner.group(_GROUP),
            now,
            AccessActor("user", OWNER),
            "share",
            (_MEMORY,),
            scope,
        ),
    )
    await ledger.append(
        viewer,
        AccessEntry(
            _VIEWER_ACCESS,
            Owner.group(_GROUP),
            now,
            AccessActor("member_bot", _VIEWER_BOT, VIEWER),
            "recall",
            (_MEMORY,),
            scope,
        ),
    )

    app = create_app(readiness=FakeReadiness())
    memory_audit.configure(app, clock, lambda: _EXPORT)
    monkeypatch.setattr(memory_audit, "identity_database", AsyncMock(return_value=group_db))

    def authenticate(ctx: TenantContext) -> None:
        principal = _issue_principal(
            kind=PrincipalKind.SESSION,
            user_id=ctx.user_id,
            session_id=ctx.user_id,
            group_ids=ctx.group_ids,
            group_write_ids=ctx.group_write_ids,
        )
        app.dependency_overrides[resolve_principal] = FakeAuth(principal).resolve_principal

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(_PATH, params={"space": scope})).status_code == 401
        authenticate(stranger)
        assert (await client.get(_PATH, params={"space": scope})).status_code == 404
        authenticate(owner)
        page = await client.get(_PATH, params={"space": scope, "memory_id": str(_MEMORY)})
        assert page.status_code == 200, page.text
        assert [row["id"] for row in page.json()["items"]] == [str(_VIEWER_ACCESS), str(_ACCESS)]

        authenticate(viewer)
        page = await client.get(_PATH, params={"space": str(_GROUP), "actor": str(VIEWER)})
        assert page.status_code == 200 and [row["id"] for row in page.json()["items"]] == [
            str(_VIEWER_ACCESS)
        ]
        csv = await client.get(_PATH, params={"space": scope, "format": "csv"})
        assert csv.status_code == 200, csv.text
        assert csv.text.splitlines() == [
            "id,at,op,decision",
            f"{_VIEWER_ACCESS},{now.isoformat()},recall,allow",
        ]
        (record,) = await ledger.page(viewer, AccessFilter(op="export"))
        assert record.id == _EXPORT and record.owner == Owner.user(VIEWER)
        assert record.memory_ids == ()

        await groups.remove_member(owner, _GROUP, VIEWER, now)
        reply = await client.get(_PATH, params={"space": scope, "format": "csv"})
        assert reply.status_code == 404 and reply.json()["error"]["code"] == "not_found"
