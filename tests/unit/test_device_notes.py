"""What one bot finds out about a device reaches the next one, marked as what it is (0011 §3.1)."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.secret_text import holds_secret
from mantle.core.tenancy import TenantContext
from mantle.gateway.device_facts import describe
from mantle.gateway.routes.device_overview import summarize
from mantle.runtime.device_notes import opening
from mantle.runtime.devices import DeviceView, build_device_tools
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolContext, ToolError, ToolRegistry, ToolResult
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_notes_fakes import InMemoryDeviceNoteStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

ME = TenantContext(UUID(int=7701))
LAB, DESK = UUID(int=7710), UUID(int=7711)
FIRST, SECOND = UUID(int=7720), UUID(int=7721)
FOUND = {"device": "lab", "kind": "software", "title": "conda", "text": "/data/miniconda3 <b>"}


@dataclass
class Case:
    calls: dict[UUID, ToolContext]
    registry: ToolRegistry
    notes: InMemoryDeviceNoteStore
    permissions: ToolPermissions
    bots: InMemoryBotStore
    bridge: AsyncMock
    clock: FakeClock

    async def use(
        self, bot: UUID, name: str, args: Mapping[str, Any], *, tainted: bool = False
    ) -> ToolResult:
        """As the native dispatcher does it: the policy first, then the tool."""
        tool, call = self.registry.get(name), self.calls[bot]
        assert tool
        if tainted:
            call = replace(call, trust="untrusted", tainted_by=(f"device:{LAB}",))
        return await self.permissions.before(call, tool, args) or await tool.handler(call, args)

    async def opening(self, bot: UUID) -> str:
        return await opening(ME, self.calls[bot].bot, bridge=self.bridge, notes=self.notes)


@pytest.fixture
async def case() -> Case:
    clock = FakeClock()
    numbers = iter(range(1, 999))

    def ids() -> UUID:
        return UUID(int=next(numbers))

    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    tasks = InMemoryTaskStore(events, lambda ctx, key: (2, "active"))
    access = InMemoryDeviceAccessStore(lambda ctx, key: True, bots)
    service = TaskService(tasks, clock, ids)
    bridge = AsyncMock()
    bridge.devices.return_value = [
        DeviceView(LAB, "Lab", True, frozenset()),
        DeviceView(DESK, "Desk", False, frozenset()),
    ]
    notes = InMemoryDeviceNoteStore(lambda ctx, d: d in (LAB, DESK))
    calls = {}
    for key, slug in ((FIRST, "first"), (SECOND, "second")):
        bot = await bots.create(
            ME, BotDraft(key, slug, slug.title(), "#4f46e5", sample_template()), clock.now()
        )
        task = await service.create(ME, TaskDraft(ids(), key, "look", {}))
        (run,) = await tasks.runs(ME, task.id)
        calls[key] = ToolContext(ME, bot, task, run)
    registry = ToolRegistry(
        build_device_tools(
            bridge=bridge,
            access=access,
            clock=clock,
            ids=ids,
            notes=notes,
            facts=AsyncMock(return_value={LAB: "Linux 6.8; 2 x RTX 3090 24 GB"}),
        )
    )
    permissions = ToolPermissions(PermissionEngine(bots, events, clock), access, clock, ids, 60)
    return Case(calls, registry, notes, permissions, bots, bridge, clock)


async def test_the_next_bot_reads_what_the_first_found_without_asking_the_owner(case: Case) -> None:
    assert await case.opening(SECOND) == ""
    # Whoever looked at a device is tainted by it. Noting what was seen needs no approval.
    saved = await case.use(FIRST, "device.note", FOUND, tainted=True)
    assert saved.ok and saved.question is None
    told = await case.opening(SECOND)
    assert f"{LAB} (1)" in told and "device.notes" in told
    assert "conda" not in told and "Lab" not in told  # Nothing a bot or device wrote.
    listed = await case.use(SECOND, "devices.list", {})
    assert "2 x RTX 3090" in listed.content and "1 notes" in listed.content
    read = await case.use(SECOND, "device.notes", {"device": "Lab"})
    assert "/data/miniconda3 <b>" in read.content and "noted by First" in read.content
    assert "2 x RTX 3090" in read.content and "out of date" not in read.content
    assert read.trust == "untrusted" and read.references == (f"device:{LAB}",)
    case.clock.advance(timedelta(days=31))
    assert "out of date" in (await case.use(SECOND, "device.notes", {"device": "Lab"})).content


async def test_the_owners_notes_are_told_at_the_start_and_stay(case: Case) -> None:
    await case.use(FIRST, "device.note", FOUND)
    (row,) = await case.notes.of_device(ME, LAB)
    await case.notes.edit(ME, replace(row, body="用 /opt/conda"))
    assert "用 /opt/conda" in await case.opening(SECOND)
    with pytest.raises(ToolError, match="owner"):
        await case.use(SECOND, "device.note", FOUND)
    read = await case.use(SECOND, "device.notes", {"device": str(LAB), "title": "CONDA"})
    assert "confirmed by the owner" in read.content
    # A long one does not crowd out the rest of the prompt.
    await case.notes.edit(ME, replace(row, version=2, body="长" * 4000))
    assert len(await case.opening(SECOND)) < 2000


async def test_a_bot_sees_only_the_devices_it_may_use(case: Case) -> None:
    await case.use(FIRST, "device.note", FOUND)
    bot = await case.bots.update(
        ME, SECOND, BotChanges(allowed_devices=(DESK,)), None, case.clock.now()
    )
    case.calls[SECOND] = replace(case.calls[SECOND], bot=bot)
    assert await case.opening(SECOND) == ""
    for name, args in (("device.notes", {"device": "Lab"}), ("device.note", FOUND)):
        with pytest.raises(ToolError, match="No such device"):
            await case.use(SECOND, name, args)


async def test_the_owners_rule_for_writing_memory_still_decides(case: Case) -> None:
    for decision in ("ask", "deny"):
        mode: Any = {
            "preset": "custom",
            "rules": [{"class": "memory.write", "decision": decision}],
        }
        bot = await case.bots.update(
            ME, FIRST, BotChanges(permission_mode=mode), None, case.clock.now()
        )
        case.calls[FIRST] = replace(case.calls[FIRST], bot=bot)
        if decision == "ask":
            assert (await case.use(FIRST, "device.note", FOUND)).question
        else:
            with pytest.raises(ToolError):
                await case.use(FIRST, "device.note", FOUND)
    assert not case.notes.rows


@pytest.mark.parametrize(
    "text",
    [
        "password: hunter2",
        "登录密码：abc123",
        "export WANDB_API_KEY=0123456789abcdef",
        "postgres://me:pw@db/x",
        "sk-ant-abcdefghijklmnop",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc",
    ],
)
async def test_secrets_are_refused(case: Case, text: str) -> None:
    with pytest.raises(ToolError, match="password, token or key"):
        await case.use(FIRST, "device.note", {**FOUND, "text": text})
    assert not case.notes.rows


@pytest.mark.parametrize(
    "text",
    [
        "密码保存在 1Password",
        "运行前先设置 WANDB_API_KEY，值找主人要",
        "source /opt/conda/bin/activate torch; CUDA_VISIBLE_DEVICES=0",
        "http://127.0.0.1:7890 是代理",
        "HF_TOKEN=$(cat ~/.hf)",
    ],
)
def test_ordinary_notes_are_not_mistaken_for_secrets(text: str) -> None:
    assert not holds_secret(text)


async def test_many_long_notes_keep_their_titles(case: Case) -> None:
    for n in range(9):
        await case.use(FIRST, "device.note", {**FOUND, "title": f"t{n}", "text": "x" * 4000})
    read = await case.use(SECOND, "device.notes", {"device": "Lab"})
    assert all(f"] t{n} (" in read.content for n in range(9))
    assert len(read.content) < 30_000 and "give this title" in read.content


def test_facts_leave_out_what_the_owner_excluded() -> None:
    seen: Any = {
        "system": {"family": "linux", "version": "6.8", "architecture": "x86_64"},
        "processor_memory": {"ram_bytes": 64 * 2**30, "model": "Ryzen"},
        "accelerators": {"gpus": [{"model": "RTX 3090", "vram_gb": 24}] * 2},
        "agents_models": {"claude": True},
    }
    assert describe(summarize(seen, ())) == (
        "Linux 6.8 x86_64; Ryzen; 64 GB RAM; 2 x RTX 3090 24 GB; agents: claude"
    )
    assert describe(summarize(seen, ("accelerators", "processor_memory"))) == (
        "Linux 6.8 x86_64; agents: claude"
    )
