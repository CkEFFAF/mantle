"""Files a bot changed and devices the user named, from the message to the reply (0015 §8–9)."""

from uuid import UUID

import pytest
from pydantic import JsonValue
from test_local_agent_bots import ALICE, LAPTOP, RUNTIME, START, World, _world

from mantle.runtime.file_changes import MAX_DIFFS, FileChanges, changed_files
from mantle.runtime.supervisor import APPROVE_ALWAYS, _spoken
from mantle.runtime.tools import Tool, ToolContext, ToolRegistry, ToolResult
from mantle.substrate.agents_fakes import InMemoryAgentStore
from mantle.substrate.agents_protocol import Adapter
from mantle.substrate.conversations_protocol import (
    MAX_CHANGED,
    USER_BLOCKS,
    InvalidMessage,
    MessageDraft,
    validate_content,
)
from mantle.substrate.tasks_protocol import TaskFilter

VPS = UUID(int=4621)


def test_blocks_carry_places_files_and_changes() -> None:
    place = {"type": "device", "device_id": str(VPS), "name": "VPS", "path": "/srv/x"}
    file = {"type": "file", "device_id": str(VPS), "name": "VPS", "path": "/srv/x/a.docx"}
    content, text = validate_content(
        [
            {"type": "text", "text": "改一下"},
            {**file, "at": "第 2 页", "quote": "旧\n句", "note": "写短些"},
            place,
        ],
        allowed=USER_BLOCKS,
    )
    assert content[2] == place
    assert text == (
        "改一下\n文件 /srv/x/a.docx（设备「VPS」）\n位置：第 2 页\n选中的内容：\n> 旧\n> 句\n"
        "要求：写短些\n（在设备「VPS」上工作，文件放在 /srv/x）"
    )
    changed = {
        "type": "files",
        "items": changed_files(VPS, [{"path": "C:\\a\\b.md", "op": "edit"}]),
    }
    assert validate_content([changed])[1] == "改动的文件：b.md"
    assert validate_content([{"type": "text", "text": "好了"}, changed])[1] == "好了"
    for bad in (changed, {**place, "path": "a\nb"}, {**place, "extra": 1}):
        with pytest.raises(InvalidMessage):
            validate_content([bad], allowed=USER_BLOCKS)


def test_device_reports_are_checked_merged_and_bounded() -> None:
    assert changed_files(VPS, "no") == []
    raw = [
        {"path": "/a", "op": "edit", "added": 1, "removed": 0, "diff": "+x\0", "secret": 1},
        {"path": "/b", "op": "chmod"},
        {"path": "/c", "op": "edit", "added": -1},
        7,
    ]
    (item,) = changed_files(VPS, raw)
    assert item == {
        "device_id": str(VPS), "path": "/a", "op": "edit", "added": 1, "removed": 0, "diff": "+x\ufffd",
    }  # fmt: skip
    changes = FileChanges()
    changes.add([{**item, "op": "create"}])
    changes.add([{**item, "added": 2, "removed": 1}])
    (block,) = changes.take()
    (merged,) = block["items"]  # type: ignore[misc]
    assert (merged["op"], merged["added"], merged["removed"]) == ("create", 3, 1)  # type: ignore[index,call-overload]
    assert changes.take() == []
    # An agent's report covers its whole run: a later one replaces the earlier.
    changes.add([item], total=True)
    changes.add([{**item, "added": 5}], total=True)
    assert changes.take()[0]["items"][0]["added"] == 5  # type: ignore[index,call-overload]
    long = "\n".join(["+" + "y" * 99] * 150)
    for n in range(MAX_CHANGED + 5):
        changes.add([{**item, "path": f"/{n}", "diff": long}])
    (block,) = changes.take()
    items = block["items"]
    assert isinstance(items, list) and len(items) == MAX_CHANGED
    assert sum(len(i.get("diff", "")) for i in items) <= MAX_DIFFS  # type: ignore[union-attr,arg-type]
    assert items[-1]["cut"] is True  # type: ignore[index,call-overload]
    validate_content([block])


async def _send(world: World, text: str, *blocks: dict[str, object]) -> None:
    content, plain = validate_content([{"type": "text", "text": text}, *blocks])
    draft = MessageDraft(
        world.id(), world.conversation.id, "user", ALICE.user_id, "user", content, plain
    )
    message = await world.conversations.post(ALICE, draft, world.clock.now())
    await world.supervisor.handle(ALICE, world.conversation, message)
    await world.supervisor.wait_idle()
    for pending in await world.access.approvals(ALICE):
        await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
        await world.supervisor.wait_idle()


def _place(device: UUID, path: str | None = None) -> dict[str, object]:
    return {"type": "device", "device_id": str(device), "name": "VPS", **({"path": path} if path else {})}  # fmt: skip


async def test_an_agents_changes_arrive_with_its_reply() -> None:
    world = await _world()
    path = "/home/me/project/a.py"
    world.device.reports = [{"acp": "file", "path": path, "op": "edit", "added": 1, "removed": 1}]
    world.device.files = [
        {"path": path, "op": "edit", "added": 2, "removed": 1, "diff": "@@ -1,1 +1,2 @@\n+x"}
    ]
    await _send(world, "改 a.py")
    reply = (await world.bot_messages())[-1]
    assert (reply.text, reply.status) == ("Answer 1: done.", "complete")
    assert reply.content == [
        {"type": "text", "text": "Answer 1: done."},
        {"type": "files", "items": [{"device_id": str(LAPTOP), **world.device.files[0]}]},
    ]
    # A run that fails after changing something still says what it changed.
    world.device.fail = True
    await _send(world, "再改")
    failed = (await world.bot_messages())[-1]
    assert [b["type"] for b in failed.content] == ["notice", "files"]
    assert failed.content[1]["items"][0]["path"] == path  # type: ignore[index,call-overload]


async def test_a_named_folder_or_device_is_where_the_agent_works() -> None:
    world = await _world()
    world.device.also = (VPS,)
    await _send(world, "开始")
    await _send(world, "在这里做", _place(LAPTOP, "/home/me/other"))
    await _send(world, "接着")
    await _send(world, "@VPS 部署", _place(VPS, "/srv/x"))
    await _send(world, "@VPS 继续", _place(VPS, "/srv/x"))
    ran = [(d, p["cwd"], p.get("session_id")) for d, p in zip(world.device.used, world.device.prompts)]  # noqa: B905  # fmt: skip
    assert ran == [
        (LAPTOP, "/home/me/project", None),
        (LAPTOP, "/home/me/other", None),
        (LAPTOP, "/home/me/project", "sess-1"),
        (VPS, "/srv/x", None),
        (VPS, "/srv/x", "sess-3"),  # The session opened there, not the first one.
    ]
    assert "文件放在 /srv/x" in str(world.device.prompts[3]["prompt"])

    await _send(world, "@VPS 没选文件夹", _place(VPS))
    assert "选好工作文件夹" in (await world.bot_messages())[-1].text
    assert len(world.device.prompts) == 5
    tasks = await world.tasks.list_tasks(ALICE, TaskFilter(), limit=20)
    assert [t.status for t in tasks].count("failed") == 1


async def test_a_native_bots_writes_wait_for_its_words_and_a_device_is_not_a_bot() -> None:
    from test_supervisor import ALICE as ALICE_TOO
    from test_supervisor import _reply
    from test_supervisor import _world as native

    world = await native([_reply("", ("device.write", {})), _reply("写好了")], [])
    change = changed_files(VPS, [{"path": "/srv/a.md", "op": "create"}])

    async def write(call: ToolContext, args: object) -> ToolResult:
        return ToolResult("Wrote 1 bytes.", files=tuple(change))

    schema: dict[str, JsonValue] = {"type": "object", "properties": {}}
    world.supervisor._runtime._registry = ToolRegistry(  # type: ignore[attr-defined]
        [Tool("device.write", "Write", schema, "read", write)]
    )
    content, plain = validate_content(
        [
            {"type": "text", "text": "@VPS 写个说明"},
            _place(VPS, "/srv"),
            {"type": "code", "text": "@y"},
        ]
    )
    draft = MessageDraft(
        world.id(), world.conversation.id, "user", ALICE_TOO.user_id, "user", content, plain
    )
    message = await world.conversations.post(ALICE_TOO, draft, world.clock.now())
    assert _spoken(message) == "VPS 写个说明"
    await world.supervisor.handle(ALICE_TOO, world.conversation, message)
    await world.supervisor.wait_idle()
    (task,) = await world.tasks.list_tasks(ALICE_TOO, TaskFilter())
    assert task.created_by["place"] == {"device_id": str(VPS), "path": "/srv"}
    (reply,) = await world.bot_messages()
    assert reply.content == [{"type": "text", "text": "写好了"}, {"type": "files", "items": change}]


async def _signed_in(*places: tuple[UUID, str]) -> InMemoryAgentStore:
    """The agents each device reports; one that reports nothing has none."""
    ledger = InMemoryAgentStore(lambda ctx, d: d in (LAPTOP, VPS), lambda ctx, run: ctx == ALICE)
    for n, device in enumerate((LAPTOP, VPS)):
        found = [
            Adapter(UUID(int=9000 + 10 * n + i), name, "acp", None, "unknown", True, START)
            for i, (where, name) in enumerate(places)
            if where == device
        ]
        await ledger.refresh(ALICE, device, found, START)
    return ledger


async def test_an_agent_missing_on_the_named_device_works_from_its_own() -> None:
    world = await _world(ledger=await _signed_in((LAPTOP, "claude")))
    world.device.inventory, world.device.also = True, (VPS,)
    await _send(world, "@VPS 看看这个代码库", _place(VPS, "/srv/x"))
    await _send(world, "@VPS 没选文件夹也行", _place(VPS))
    await _send(world, "回到本机")
    assert world.device.used == [LAPTOP] * 3
    assert {p["cwd"] for p in world.device.prompts} == {"/home/me/project"}
    first, second, third = (str(p["prompt"]) for p in world.device.prompts)
    for prompt in (first, second):
        assert f"VPS (device_id {VPS})" in prompt and "running on Laptop" in prompt
    assert "/srv/x" in first and "[Mantle]" not in third
    tasks = await world.tasks.list_tasks(ALICE, TaskFilter(), limit=20)
    assert {t.status for t in tasks} == {"done"}


@pytest.mark.parametrize("name", ["claude", "claude-local"])
async def test_an_agent_present_on_the_named_device_runs_there(name: str) -> None:
    # The bot's own device may call it "claude-local"; elsewhere it is plain "claude".
    runtime: dict[str, JsonValue] = {**RUNTIME, "agent": name}
    world = await _world(ledger=await _signed_in((LAPTOP, name), (VPS, "claude")), runtime=runtime)
    world.device.inventory, world.device.also = True, (VPS,)
    await _send(world, "@VPS 部署", _place(VPS, "/srv/x"))
    assert (world.device.used, world.device.prompts[0]["cwd"]) == ([VPS], "/srv/x")
    assert "[Mantle]" not in str(world.device.prompts[0]["prompt"])


async def test_work_about_another_device_resumes_when_the_agents_own_returns() -> None:
    world = await _world(ledger=await _signed_in((LAPTOP, "claude")))
    world.device.inventory, world.device.also = True, (VPS,)
    world.device.online = False
    await _send(world, "@VPS 看看", _place(VPS, "/srv/x"))
    assert world.device.prompts == []
    # The named device was never what it waited for.
    assert await world.supervisor.resume_waiting(ALICE, "device", UUID(int=77)) == 0
    world.device.online = True
    assert await world.supervisor.resume_waiting(ALICE, "device", LAPTOP) == 1
    await world.supervisor.wait_idle()
    for pending in await world.access.approvals(ALICE):
        await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
        await world.supervisor.wait_idle()
    assert world.device.used == [LAPTOP]
