"""Read-only snapshots cannot grant access or mix revisions, actors or tenants."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.permissions import ActionClass
from mantle.core.tenancy import TenantContext
from mantle.runtime.bot_capabilities import CapabilityService
from mantle.runtime.tools import Tool, ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotConflict, BotDraft, BotNotFound
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.memory_access_log_fakes import InMemoryMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import AccessActor, AccessEntry
from mantle.substrate.protocol import Owner
from mantle.substrate.skills_fakes import InMemorySkillStore
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot

USER = TenantContext(UUID(int=1001))
BOT, OTHER = UUID(int=1002), UUID(int=1003)
ROOT = f"user:{USER.user_id}"
PROJECT = ROOT + "/domain:learning/project:course"
HOST = UUID(int=1004)


async def make_service() -> CapabilityService:
    clock = FakeClock()
    skills = InMemorySkillStore()
    bots = InMemoryBotStore(InMemoryEventLog(clock), skills=skills)
    await bots.create(
        USER,
        BotDraft(BOT, "reader", "Reader", "#ffffff", sample_template(), projects=(PROJECT,)),
        clock.now(),
    )
    spaces = FakeWorkspaceStore({(USER.user_id, BOT)})
    spaces.activity[USER.user_id, BOT] = (1, 2, 3)
    await spaces.ensure(
        USER,
        tuple(
            Workspace(
                UUID(int=i + 1),
                key,
                ROOT + "/domain:" + key,
                key,
                key,
                i,
                False,
                {"memory.read_scopes": [PROJECT, ROOT + "/agent:hidden"]} if i == 0 else {},
                1,
                (WorkspaceBot(BOT, primary=i == 0),) if i != 2 else (),
            )
            for i, key in enumerate(("learning", "daily", "research"))
        ),
        clock.now(),
    )
    duties = InMemoryDutyStore({USER.user_id: {BOT, OTHER}})
    await duties.assign(USER, "learning.write", BOT, clock.now())
    await duties.assign(USER, "learning.review", OTHER, clock.now())
    access = InMemoryMemoryAccessLog()
    for index, key in enumerate((BOT, OTHER)):
        await access.append(
            USER,
            AccessEntry(
                UUID(int=50 + index),
                Owner.user(USER.user_id),
                clock.now(),
                AccessActor("bot", key, USER.user_id),
                "recall",
                (UUID(int=90),),
            ),
        )
    registry = ToolRegistry(
        [
            Tool(name, "", {}, "read", AsyncMock())
            for name in (
                "memory.recall",
                "learning.graph",
                "daily.todos.list",
                "ask_user",
                "memory.propose_shared",
            )
        ],
        workspaces=spaces,
    )
    tasks = AsyncMock()
    tasks.list_tasks.return_value = [
        SimpleNamespace(bot_id=b, status="done", created_at=clock.now(), title="private-task-title")
        for b in (BOT, OTHER)
    ]
    memory = AsyncMock()
    memory.active_count.return_value = 7
    return CapabilityService(
        bots,
        spaces,
        registry,
        skills,
        duties,
        AsyncMock(),
        tasks,
        access,
        memory,
        AsyncMock(return_value=()),
        clock,
        timedelta(seconds=10),
        True,
    )


async def test_preview_intersects_domains_roots_and_policy_and_drops_revoked_membership() -> None:
    service = await make_service()
    report = await service.preview(USER, BOT)
    assert report.duties == ("learning.write",)
    assert {t.name: t.source for t in report.tools} == {
        "ask_user": "default",
        "memory.recall": "explicit",
        "learning.graph": "workspace",
    }
    assert report.memory and report.memory.private_count == 7
    assert report.memory.scopes[0].roots == (ROOT, PROJECT)
    assert len(report.memory.recent) == 1 and report.memory.recent[0].hits == 1
    assert len(report.recent_tasks) == 1 and "private-task-title" not in repr(report)
    assert not hasattr(report.recent_tasks[0], "title")
    assert set(report.permissions) == set(get_args(ActionClass.__value__))
    assert report.permissions["device.share"] == "deny"
    assert (report.pending, report.running, report.automation_count) == (1, 2, 3)
    await service.workspaces.replace_bots(USER, UUID(int=1), 1, (), service.clock.now())
    assert "learning.graph" not in {t.name for t in (await service.preview(USER, BOT)).tools}
    await service.bots.update(
        USER,
        BOT,
        BotChanges(
            permission_mode={
                "preset": "custom",
                "rules": [{"class": "read", "scope": PROJECT, "decision": "deny"}],
            }
        ),
        1,
        service.clock.now(),
    )
    narrowed = await service.preview(USER, BOT)
    assert narrowed.memory and PROJECT not in narrowed.memory.scopes[0].roots
    await service.bots.update(USER, BOT, BotChanges(status="paused"), 2, service.clock.now())
    paused = await service.preview(USER, BOT)
    assert set(paused.permissions.values()) == {"deny"}
    assert paused.memory and all(not s.roots for s in paused.memory.scopes)


async def test_execution_preview_excludes_paths_foreign_and_revoked_devices() -> None:
    service = await make_service()
    devices = AsyncMock()
    preview = AsyncMock(return_value=())
    service = replace(service, devices=devices, connectors=preview)
    now = service.clock.now()
    device = SimpleNamespace(
        id=HOST,
        name="lab",
        owner_id=USER.user_id,
        revoked_at=None,
        last_seen_at=now,
        status="online",
    )
    devices.get.return_value = device
    await service.bots.update(
        USER,
        BOT,
        BotChanges(
            runtime={
                "kind": "acp",
                "device_id": str(HOST),
                "agent": "codex",
                "cwd": "/private/path",
                "fallback": "native",
            },
            home_device=HOST,
            allowed_devices=(HOST,),
        ),
        1,
        now,
    )
    report = await service.preview(USER, BOT)
    assert report.executor.kind == "local_agent" and report.executor.fallback == "native"
    assert report.devices[0].allowed and report.devices[0].online and report.devices[0].preferred
    assert "/private" not in repr(report)
    assert preview.await_args and preview.await_args.args[-1] == frozenset({HOST})
    device.last_seen_at = now - timedelta(seconds=30)
    assert not (await service.preview(USER, BOT)).devices[0].online
    device.revoked_at = now
    preview.reset_mock()
    assert not (await service.preview(USER, BOT)).devices
    device.revoked_at = None
    device.owner_id = OTHER
    assert not (await service.preview(USER, BOT)).devices
    preview.assert_not_awaited()


async def test_wrong_owner_or_changed_version_does_not_receive_snapshot() -> None:
    service = await make_service()
    with pytest.raises(BotNotFound):
        await service.preview(TenantContext(OTHER), BOT)
    bot = await service.bots.get(USER, BOT)
    assert bot
    bots = AsyncMock()
    changed = replace(service, bots=bots)
    bots.get.side_effect = [bot, replace(bot, version=bot.version + 1)]
    with pytest.raises(BotConflict):
        await changed.preview(USER, BOT)
    bots.get.side_effect = [bot, None]
    with pytest.raises(BotNotFound):
        await changed.preview(USER, BOT)
