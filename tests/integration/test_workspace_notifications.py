"""W-02 contracts for privately resolving workspace notification overrides."""

from dataclasses import replace

import pytest
from test_group_store import group_db as group_db
from test_workspace_store import BOTS, ME, NOW, ONE, THEM, defaults
from test_workspace_store import workspace_db as workspace_db

from mantle.core.fakes import FakeClock
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_fakes import InMemoryInboxStore
from mantle.substrate.inbox_protocol import NoticeSource, QuietHours, WorkspaceNotifications
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def inbox_routes(request):
    clock = FakeClock(NOW)
    if request.param == "postgres":
        db = request.getfixturevalue("workspace_db")
        return PostgresWorkspaceStore(db), PostgresInboxStore(db, PostgresEventLog(db, clock))
    workspaces = FakeWorkspaceStore(set(BOTS))
    return workspaces, InMemoryInboxStore(InMemoryEventLog(clock), workspaces=workspaces)


async def test_inbox_workspace_settings_tenant_boundary_and_reset(inbox_routes):
    spaces, inbox = inbox_routes
    research, learning, daily = defaults()
    settings = {
        "notify.channels": [],
        "notify.quiet_hours": {"start": "18:00", "end": "07:00", "tz": "Asia/Shanghai"},
        "routing.profile": "not-for-notifications",
    }
    await spaces.ensure(ME, (replace(research, settings=settings), learning, daily), NOW)
    source = NoticeSource(bot_id=ONE)
    assert await inbox.workspace_settings(ME, source) == WorkspaceNotifications(
        frozenset(), QuietHours(enabled=True, start="18:00", end="07:00", time_zone="Asia/Shanghai")
    )
    assert await inbox.workspace_settings(THEM, source) == WorkspaceNotifications()
    assert await inbox.workspace_settings(ME, NoticeSource()) == WorkspaceNotifications()
    await spaces.update(ME, research, NOW)
    assert await inbox.workspace_settings(ME, source) == WorkspaceNotifications()
