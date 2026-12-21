"""No child processes, sockets or OS prompts. Exercise real MCP framing and device dispatch."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_device.connection import _invoke, _Wire
from mantle_device.errors import OperationError
from mantle_device.operations import Operations
from mantle_protocol import InvokeFrame, InvokePayload, ResultFrame, decode_frame

SESSION = UUID(int=8)
BASE = {"session": SESSION.hex, "command_ref": "papers"}
OPEN = {**BASE, "hold": True}
CALL = {**BASE, "name": "read", "arguments": {"item": "private argument"}}
INIT = {
    "protocolVersion": "2025-06-18",
    "serverInfo": {"name": "test", "version": "1"},
    "capabilities": {"tools": {}},
}
TOOL = {"name": "read", "inputSchema": {"type": "object"}}
REPLY = {"content": [{"type": "text", "text": "private response"}]}


def line(ident, result):
    return json.dumps({"jsonrpc": "2.0", "id": ident, "result": result}).encode() + b"\n"


@pytest.fixture
def local(tmp_path, monkeypatch):
    program = [str(tmp_path / "papers.exe"), "--stdio"]
    monkeypatch.setenv("MANTLE_MCP_STDIO", json.dumps({"papers": program}))
    proc = Mock()
    proc.wait = AsyncMock()
    proc.stdin.drain = AsyncMock()
    proc.stdout.readline = AsyncMock(
        side_effect=[
            line(1, INIT),
            line(2, {"tools": [], "nextCursor": "next"}),
            line(3, {"tools": [TOOL]}),
            line(18, REPLY),
        ]
    )
    spawn = AsyncMock(return_value=proc)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    stop = AsyncMock()
    monkeypatch.setattr("mantle_device.operations._stop", stop)
    return Operations(tmp_path), proc, spawn, stop


async def test_framed_single_use_and_no_environment_inheritance(local):
    ops, proc, spawn, stop = local
    log = AsyncMock()
    assert await ops.run("connector.open", OPEN, log) == [TOOL]
    assert not stop.called
    assert await ops.run("connector.call", CALL, log) == REPLY
    with pytest.raises(OperationError):
        await ops.run("connector.call", CALL, log)
    spawn.assert_awaited_once()
    args, options = spawn.await_args
    assert args == (str(ops.directory / "papers.exe"), "--stdio")
    assert Path(args[0]).is_absolute() and not options.get("shell")
    assert set(options["env"]) <= {"SystemRoot"} and options["stderr"] == asyncio.subprocess.DEVNULL
    messages = [json.loads(c.args[0]) for c in proc.stdin.write.call_args_list]
    assert [m["method"] for m in messages] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/list",
        "tools/call",
    ]
    assert messages[-1]["params"] == {"name": "read", "arguments": CALL["arguments"]}
    stop.assert_awaited_once_with(proc)
    log.assert_not_called()


@pytest.mark.parametrize(
    "extra",
    [
        {"command_ref": "missing"},
        {"command_ref": "a;who"},
        {"command": "hidden"},
        {"argv": []},
        {"env": {}},
        {"hold": 1},
        {"session": "other"},
    ],
)
async def test_unknown_alias_or_extra_arguments_never_launch(local, extra):
    ops, _, spawn, _ = local
    with pytest.raises(OperationError) as failed:
        await ops.run("connector.open", {**OPEN, **extra}, AsyncMock())
    assert "hidden" not in str(failed.value)
    spawn.assert_not_called()


@pytest.mark.parametrize("case", ["remove", "disconnect", "not-listed", "cancel", "list-only"])
async def test_cleanup_without_call(local, monkeypatch, case):
    ops, proc, _, stop = local
    log = AsyncMock()
    assert await ops.run("connector.open", {**OPEN, "hold": case != "list-only"}, log) == [TOOL]
    if case == "remove":
        monkeypatch.delenv("MANTLE_MCP_STDIO")
    if case == "disconnect":
        ops.close_transfers(reconnect=True)
    if case == "cancel":
        await ops.run("connector.close", BASE, log)
        await asyncio.sleep(0)
    with pytest.raises(OperationError):
        await ops.run(
            "connector.call", {**CALL, "name": "other" if case == "not-listed" else "read"}, log
        )
    await asyncio.sleep(0)
    stop.assert_awaited_once_with(proc)
    assert not any(b"tools/call" in c.args[0] for c in proc.stdin.write.call_args_list)
    log.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        b"secret diagnostics\n",
        line(2, INIT),
        line(1, {}),
        b'{"jsonrpc":"2.0","id":1,"id":1,"result":{}}\n',
        b"x" * (512 * 1024) + b"\n",
    ],
)
async def test_bad_peer_is_bounded_and_silent(local, invalid):
    ops, proc, _, stop = local
    proc.stdout.readline.side_effect = [invalid]
    log = AsyncMock()
    with pytest.raises(OperationError) as failed:
        await ops.run("connector.open", OPEN, log)
    assert str(failed.value) == "Device connector unavailable"
    stop.assert_awaited_once()
    log.assert_not_called()


async def test_only_negotiated_invoke_on_bound_session(local):
    ops, _, spawn, stop = local
    socket = AsyncMock()
    wire = _Wire(socket)
    assert "connector.stdio.v1" in ops.features()
    for features, ident, ok in [
        ({"invoke.v1"}, SESSION, False),
        ({"connector.stdio.v1"}, SESSION, False),
        (set(ops.features()), UUID(int=9), False),
        (set(ops.features()), SESSION, True),
    ]:
        wire.negotiated = frozenset(features)
        frame = InvokeFrame(
            id=1,
            p=InvokePayload(
                op="connector.open", args={**BASE, "hold": False}, run_id=str(ident), lease_epoch=0
            ),
        )
        await _invoke(wire, ops, frame)
        reply = decode_frame(socket.send.await_args.args[0])
        assert isinstance(reply, ResultFrame) and reply.p.ok is ok
    spawn.assert_awaited_once()
    stop.assert_awaited_once()


def test_registration_is_opt_in(monkeypatch, tmp_path):
    monkeypatch.delenv("MANTLE_MCP_STDIO", raising=False)
    assert "connector.stdio.v1" not in Operations(tmp_path).features()
