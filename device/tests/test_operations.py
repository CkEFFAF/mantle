"""Operations stay inside allowed folders, stream output and stop on cancel."""

import asyncio
import base64
import json
import os
import sys
from pathlib import Path

import httpx
import pytest
from mantle_device.cli import main
from mantle_device.files import whole_filesystem
from mantle_device.local_model import LocalModel
from mantle_device.operations import OperationError, Operations, allowed_roots, set_allowed
from mantle_protocol.model_completion import (
    MODEL_COMPLETE,
    LocalCompletionResult,
    loopback_base_url,
    model_id_feature,
)


@pytest.fixture
def ops(tmp_path: Path) -> Operations:
    config = tmp_path / "config"
    config.mkdir()
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    set_allowed(config, [work])
    return Operations(config)


async def _quiet(level: str, message: str) -> None:
    return None


async def test_everything_is_open_until_the_owner_chooses_folders(tmp_path: Path) -> None:
    config, work = (tmp_path / name for name in ("config", "work"))
    for folder in (config, work):
        folder.mkdir()
    (config / "enrollment.json").write_text("{}")
    fresh = Operations(config)
    info = await fresh.run("system.info", {}, _quiet)
    assert info["allowed"] == [str(root) for root in whole_filesystem()]  # type: ignore[index]
    assert Path(info["home"]).is_dir()  # type: ignore[index]
    page = await fresh.run("files.list", {"path": str(tmp_path)}, _quiet)
    # The device's own credentials stay hidden all the same.
    assert [row["name"] for row in page["entries"]] == ["work"]  # type: ignore[index]
    with pytest.raises(OperationError):
        await fresh.run("files.read", {"path": str(config / "enrollment.json")}, _quiet)

    def cli(*args: str) -> None:
        assert main(["--config-dir", str(config), "device", *args]) == 0

    cli("allow", str(work))
    assert allowed_roots(config) == [work.resolve()]
    cli("allow", "--all")
    assert allowed_roots(config) == whole_filesystem()
    (config / "allowed.json").write_text("not json")
    assert allowed_roots(config) == []


async def test_nothing_is_allowed_after_the_owner_closes_every_folder(tmp_path: Path) -> None:
    blank = Operations(tmp_path)
    set_allowed(tmp_path, [])
    with pytest.raises(OperationError) as refused:
        await blank.run("files.list", {"path": str(tmp_path)}, _quiet)
    assert refused.value.code == "forbidden"
    info = await blank.run("system.info", {}, _quiet)
    assert info["allowed"] == []  # type: ignore[index]


async def test_device_model_is_opt_in_and_uses_only_configured_models(tmp_path, monkeypatch):
    monkeypatch.delenv("MANTLE_DEVICE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("MANTLE_DEVICE_LOCAL_MODEL_URL", raising=False)
    args = {"messages": [{"role": "user", "content": "Summarize these sample notes"}]}
    absent = Operations(tmp_path)
    assert MODEL_COMPLETE not in absent.features()
    with pytest.raises(OperationError, match="no local model"):
        await absent.run(MODEL_COMPLETE, args, _quiet)
    with pytest.raises(ValueError):
        loopback_base_url("http://example.test:8080/v1")

    async def answer(self, request):
        assert self.base_url == "http://127.0.0.1:11434/v1"
        assert self.model == "qwen3:4b"
        assert request.messages[0].content == args["messages"][0]["content"]
        return LocalCompletionResult(model=self.model, content="Fixture summary")

    monkeypatch.setenv("MANTLE_DEVICE_LOCAL_MODEL_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("MANTLE_DEVICE_LOCAL_MODEL", "fixture:cloud")
    assert MODEL_COMPLETE not in Operations(tmp_path).features()
    monkeypatch.setenv("MANTLE_DEVICE_LOCAL_MODEL", "qwen3:4b")
    monkeypatch.setattr(LocalModel, "complete", answer)
    configured = Operations(tmp_path)
    assert MODEL_COMPLETE in configured.features()
    with pytest.raises(OperationError, match="configured device model changed"):
        await configured.run(MODEL_COMPLETE, args, _quiet)
    args["model_id"] = model_id_feature("qwen3:4b")
    reply = await configured.run(MODEL_COMPLETE, args, _quiet)
    assert reply["content"] == "Fixture summary"
    with pytest.raises(OperationError, match="Invalid local model request"):
        await configured.run(MODEL_COMPLETE, {**args, "model": "not-configured"}, _quiet)


async def test_local_model_transport_failure_is_sanitized(tmp_path, monkeypatch):
    model = LocalModel("http://127.0.0.1:11434", "qwen3:4b")
    ops = Operations(tmp_path, local_model=model)
    args = {
        "model_id": model_id_feature(model.model),
        "messages": [{"role": "user", "content": "Example"}],
    }

    async def unavailable(request):
        raise httpx.ConnectError("private diagnostic")

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(unavailable), **kwargs),
    )
    with pytest.raises(OperationError, match="^The device model is unavailable$") as error:
        await ops.run(MODEL_COMPLETE, args, _quiet)
    assert error.value.code == "provider_unavailable"


async def test_paths_cannot_escape_the_allowed_folder(ops: Operations, tmp_path: Path) -> None:
    work = tmp_path / "work"
    (tmp_path / "secret.txt").write_text("no")
    (work / "link").symlink_to(tmp_path / "secret.txt")
    for path in (str(tmp_path / "secret.txt"), str(work / ".." / "secret.txt"), str(work / "link")):
        with pytest.raises(OperationError) as refused:
            await ops.run("files.read", {"path": path}, _quiet)
        assert refused.value.code == "forbidden"
    assert allowed_roots(ops.directory) == [work.resolve()]


async def test_writes_and_bot_reads_respect_resolved_roots(ops: Operations, tmp_path: Path) -> None:
    work = tmp_path / "work"
    other = tmp_path / "other"
    other.mkdir()
    original = other / "original.txt"
    original.write_bytes(b"original")
    alias = work / "alias"
    alias.symlink_to(original)
    for mode in ("overwrite", "append"):
        with pytest.raises(OperationError, match="outside the allowed folders"):
            await ops.run("files.write", {"path": str(alias), "mode": mode, "data": "eA=="}, _quiet)
    set_allowed(ops.directory, [work, other])
    with pytest.raises(OperationError, match="outside the granted folder"):
        await ops.run("files.read", {"path": str(alias), "allowed_root": str(work)}, _quiet)
    assert original.read_bytes() == b"original"


async def test_files_round_trip_in_chunks(ops: Operations, tmp_path: Path) -> None:
    target = tmp_path / "work" / "notes" / "a.txt"
    data = base64.b64encode(b"hello world").decode()
    written = await ops.run("files.write", {"path": str(target), "data": data}, _quiet)
    assert written == {"path": str(target), "written": 11}
    with pytest.raises(OperationError):
        await ops.run("files.write", {"path": str(target), "data": data}, _quiet)
    chunk = await ops.run("files.read", {"path": str(target), "offset": 6, "length": 3}, _quiet)
    assert base64.b64decode(chunk["data"]) == b"wor" and chunk["eof"] is False  # type: ignore[index]
    listing = await ops.run("files.list", {"path": str(target.parent)}, _quiet)
    assert [e["name"] for e in listing["entries"]] == ["a.txt"]  # type: ignore[index]


async def test_transfer_replaces_a_file_only_on_commit(ops: Operations, tmp_path: Path) -> None:
    file = tmp_path / "work" / "receiver"
    file.write_bytes(b"original")
    request = {"path": str(file), "transfer_id": "f20ce764-fcae-44d7-a73f-278490b4e380"}
    chunk = {**request, "mode": "stage", "offset": 0, "data": "bmV3", "overwrite": True}
    await ops.run("files.write", chunk, _quiet)
    assert file.read_bytes() == b"original"
    await ops.run("files.write", {**request, "mode": "abort"}, _quiet)
    assert list(file.parent.iterdir()) == [file]
    await ops.run("files.write", chunk, _quiet)
    await ops.run("files.write", {**request, "mode": "commit", "offset": 3}, _quiet)
    assert file.read_bytes() == b"new"
    assert list(file.parent.iterdir()) == [file]


async def test_commands_stream_lines_and_report_exit_codes(ops: Operations, tmp_path: Path) -> None:
    lines: list[tuple[str, str]] = []

    async def collect(level: str, message: str) -> None:
        lines.append((level, message))

    code = "import sys; print('one'); print('two'); print('bad', file=sys.stderr); sys.exit(3)"
    result = await ops.run(
        "shell.exec", {"argv": [sys.executable, "-c", code], "cwd": str(tmp_path / "work")}, collect
    )
    assert result["exit_code"] == 3 and result["timed_out"] is False  # type: ignore[index]
    assert ("info", "one") in lines and ("error", "bad") in lines
    assert "two" in result["stdout_tail"]  # type: ignore[index]
    with pytest.raises(OperationError):
        await ops.run("shell.exec", {"argv": ["true"], "cwd": str(tmp_path)}, collect)


async def test_timeouts_and_cancellation_stop_the_process(ops: Operations, tmp_path: Path) -> None:
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    cwd = str(tmp_path / "work")
    result = await ops.run("shell.exec", {"argv": sleeper, "cwd": cwd, "timeout_s": 0.3}, _quiet)
    assert result["timed_out"] is True  # type: ignore[index]
    task = asyncio.create_task(ops.run("shell.exec", {"argv": sleeper, "cwd": cwd}, _quiet))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_an_acp_agent_runs_in_an_allowed_folder(ops: Operations, tmp_path: Path) -> None:
    from mantle_device.acp import set_agent

    fake = Path(__file__).with_name("fake_acp_agent.py")
    set_agent(ops.directory, "fake", [sys.executable, str(fake)])
    events: list[str] = []

    async def collect(level: str, message: str) -> None:
        events.append(message)

    work = tmp_path / "work"
    target = work / "notes.md"
    result = await ops.run(
        "agent.run",
        {"agent": "fake", "cwd": str(work), "prompt": f"write|{target}"},
        collect,
    )
    assert result["text"] == "chose=no read=hi outside=True"  # type: ignore[index]
    assert (result["session_id"], result["tool_calls"]) == ("s-1", 1)  # type: ignore[index]
    assert target.read_text() == "hi\n"
    (changed,) = result["files"]  # type: ignore[index]
    assert (changed["path"], changed["op"], changed["added"]) == (str(target), "create", 1)
    assert any('"permission"' in e and "Edit notes.md" in e for e in events)
    assert any('"text"' in e for e in events)

    resumed = await ops.run(
        "agent.run",
        {"agent": "fake", "cwd": str(work), "prompt": f"again|{target}", "session_id": "s-1"},
        collect,
    )
    assert resumed["session_id"] == "s-1"  # type: ignore[index]
    assert "OLD HISTORY" not in resumed["text"]  # type: ignore[index]
    with pytest.raises(OperationError) as missing:
        await ops.run("agent.run", {"agent": "nope", "cwd": str(work), "prompt": "x"}, collect)
    assert missing.value.code == "not_found"


async def test_a_cancelled_agent_turn_names_its_session_and_ends_in_order(
    ops: Operations, tmp_path: Path
) -> None:
    from mantle_device.acp import set_agent

    set_agent(
        ops.directory,
        "fake",
        [sys.executable, str(Path(__file__).with_name("fake_acp_agent.py"))],
    )
    opened = asyncio.Event()

    async def collect(level: str, message: str) -> None:
        if json.loads(message) == {"acp": "session", "id": "s-1"}:
            opened.set()

    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    args = {"agent": "fake", "cwd": str(work), "allowed_root": str(work), "prompt": "hold"}
    turn = asyncio.create_task(ops.run("agent.run", args, collect))
    await asyncio.wait_for(opened.wait(), 10)
    await asyncio.sleep(0.2)
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn
    # The agent was asked to stop and could write its session down before it ended.
    assert (work / "saved").read_text() == "s-1"


async def test_a_research_chat_reaches_the_agent_as_environment(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mantle_device.acp import set_agent
    from mantle_device.operations import research_env

    fake = Path(__file__).with_name("fake_acp_agent.py")
    set_agent(ops.directory, "fake", [sys.executable, str(fake)])
    monkeypatch.setenv("MANTLE_TOKEN", "configured-on-device")
    monkeypatch.delenv("MANTLE_URL", raising=False)
    monkeypatch.setenv("MANTLE_SCOPE", "stale")
    monkeypatch.setenv("MANTLE_TASK_ID", "stale")
    monkeypatch.setenv("MANTLE_DATABASE_URL", "must-not-be-forwarded")
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    owner = "0190a000-0000-7000-8000-000000000001"
    research = {
        "scope": f"user:{owner}/domain:research/project:vision",
        "conversation_id": "0190a000-0000-7000-8000-000000000002",
        "bot_id": "0190a000-0000-7000-8000-000000000003",
        "task_id": "0190a000-0000-7000-8000-000000000004",
    }

    async def quiet(level: str, message: str) -> None:
        return None

    result = await ops.run(
        "agent.run",
        {"agent": "fake", "cwd": str(work), "prompt": "env", "research": research},
        quiet,
    )
    seen = json.loads(result["text"])  # type: ignore[index]
    assert seen == {
        "MANTLE_BOT_ID": research["bot_id"],
        "MANTLE_CONVERSATION_ID": research["conversation_id"],
        "MANTLE_SCOPE": research["scope"],
        "MANTLE_TASK_ID": research["task_id"],
        "MANTLE_PYTHON": sys.executable,
        "MANTLE_TOKEN": "configured-on-device",
    }
    plain = await ops.run("agent.run", {"agent": "fake", "cwd": str(work), "prompt": "env"}, quiet)
    assert json.loads(plain["text"]) == {  # type: ignore[index]
        "MANTLE_PYTHON": sys.executable,
        "MANTLE_TOKEN": "configured-on-device",
    }
    assert research_env({**research, "scope": "user:x/domain:daily/project:y"}) is None
    assert research_env({**research, "bot_id": "not-a-uuid"}) is None
    assert research_env("nope") is None
    assert research_env({**research, "scope": research["scope"] + "/task:x"}) is None
    assert research_env({**research, "scope": research["scope"] + "\n"}) is None
    assert research_env({**research, "scope": research["scope"].replace(owner, "-" * 36)}) is None


def test_only_device_sdk_settings_are_forwarded_to_non_duty_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mantle_device.acp import _agent_environment

    monkeypatch.setenv("MANTLE_URL", "https://example.invalid")
    monkeypatch.setenv("MANTLE_TOKEN", "device-fixture")
    monkeypatch.setenv("MANTLE_E2E_PASS", "test-fixture")
    monkeypatch.setenv("MANTLE_BOT_ID", "stale")
    research = {
        k: "current"
        for k in ("MANTLE_SCOPE", "MANTLE_BOT_ID", "MANTLE_CONVERSATION_ID", "MANTLE_TASK_ID")
    }
    supplied = {**research, "MANTLE_TOKEN": "unexpected", "MANTLE_URL": "unexpected"}
    env = _agent_environment(False, supplied)
    assert {k: v for k, v in env.items() if k.startswith("MANTLE_")} == {
        "MANTLE_URL": "https://example.invalid",
        "MANTLE_TOKEN": "device-fixture",
        **research,
    }
    assert not any(k.startswith("MANTLE_") for k in _agent_environment(True, supplied))
    assert "MANTLE_BOT_ID" not in _agent_environment(False, {"MANTLE_SCOPE": "partial"})


@pytest.mark.parametrize(
    ("answers", "chosen"),
    [
        (["pending", "approved"], "yes"),
        (["denied"], "no"),
        (["unknown"], "no"),
        (["unavailable"], "no"),
    ],
)
async def test_agent_permission_requests_wait_for_the_owner(
    ops: Operations,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answers: list[str],
    chosen: str,
) -> None:
    from mantle_device import acp
    from mantle_device.acp import set_agent

    monkeypatch.setattr(acp, "UNKNOWN_LIMIT", 1)
    fake = Path(__file__).with_name("fake_acp_agent.py")
    set_agent(ops.directory, "fake", [sys.executable, str(fake)])
    events: list[str] = []
    asked: list[dict[str, object]] = []

    async def collect(level: str, message: str) -> None:
        events.append(message)

    async def gateway(tool: str, args: dict[str, object]) -> tuple[bool, str]:
        if tool != "agent.permission":
            return True, "[]"
        asked.append(args)
        status = answers[min(len(asked), len(answers)) - 1]
        if status == "unavailable":
            return False, "This tool is not available to agents"
        return True, json.dumps({"status": status})

    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    target = work / "notes.md"
    result = await ops.run(
        "agent.run",
        {"agent": "fake", "cwd": str(work), "allowed_root": str(work), "prompt": f"w|{target}"},
        collect,
        gateway,
    )
    assert result["text"].startswith(f"chose={chosen} ")  # type: ignore[index]
    reports = [json.loads(e) for e in events if e.startswith('{"acp": "permission"')]
    (report,) = reports
    assert report["title"] == "Edit notes.md" and report["kind"] == "edit"
    assert report["paths"] == [str(target)] and str(target) in report["detail"]
    assert all("must-stay-local" not in e for e in events)
    assert {call["request"] for call in asked} == {report["request"]}
    assert [json.loads(e) for e in events if '"acp": "plan"' in e] == [
        {
            "acp": "plan",
            "entries": ["Read notes", "Edit notes"],
            "states": ["completed", "in_progress"],
        }
    ]
    done = [json.loads(e) for e in events if '"permission_done"' in e]
    assert done == [
        {"acp": "permission_done", "request": report["request"], "approved": chosen == "yes"}
    ]


async def test_the_agent_mcp_session_cannot_reach_the_permission_channel() -> None:
    from mantle_device.mcp import ToolRelay, _RelayClient

    reached: list[str] = []

    async def gateway(tool: str, args: dict[str, object]) -> tuple[bool, str]:
        reached.append(tool)
        return True, json.dumps({"status": "approved"})

    async with ToolRelay(gateway) as relay:
        client = await asyncio.to_thread(_RelayClient, relay.port, relay.token)
        answer = await asyncio.to_thread(client.call, "agent.permission", {"request": "x"})
        alias = await asyncio.to_thread(client.call, "mantle.agent.permission", {"request": "x"})
    assert alias == answer == (False, "Invalid tool call") and reached == []


async def test_agents_reach_mantle_tools_through_the_session_mcp_server(
    ops: Operations, tmp_path: Path
) -> None:
    from mantle_device.acp import set_agent

    fake = Path(__file__).with_name("fake_acp_agent.py")
    set_agent(ops.directory, "fake", [sys.executable, str(fake)])
    calls: list[tuple[str, dict[str, object]]] = []

    async def gateway(tool: str, args: dict[str, object]) -> tuple[bool, str]:
        calls.append((tool, args))
        if tool == "mantle.tools":
            return True, '[{"name": "memory.recall", "description": "Recall", "inputSchema": {}}]'
        return True, "Use the VG150 split"

    async def quiet(level: str, message: str) -> None:
        return None

    work = tmp_path / "work"
    # Running MCP must not import a package with the same name from the project.
    shadow = work / "mantle_device"
    shadow.mkdir()
    (shadow / "__init__.py").write_text("raise AssertionError('project shadow')")
    result = await ops.run(
        "agent.run", {"agent": "fake", "cwd": str(work), "prompt": "mcp|x"}, quiet, gateway
    )
    assert result["text"] == "tools=memory.recall recall=Use the VG150 split error=False"  # type: ignore[index]
    assert calls == [("mantle.tools", {}), ("memory.recall", {"query": "split"})]

    async def write_tool(tool, args):
        calls.append((tool, args))
        if tool == "mantle.tools":
            return True, '[{"name":"memory.remember","description":"Remember","inputSchema":{}}]'
        return True, "Recorded"

    stored = await ops.run(
        "agent.run",
        {
            "agent": "fake",
            "cwd": str(work),
            "allowed_root": str(work),
            "prompt": "mcp|remember",
            "brief": "Context from Mantle",
            "session_id": "s-1",
        },
        quiet,
        write_tool,
    )
    assert stored["text"] == "tools=memory.remember remember=Recorded error=False"
    assert calls[-2:] == [
        ("mantle.tools", {}),
        ("memory.remember", {"kind": "fact", "content": "Validation uses split B."}),
    ]

    # Without a gateway that takes tool calls, the agent gets no MCP server.
    plain = await ops.run(
        "agent.run", {"agent": "fake", "cwd": str(work), "prompt": "mcp|x"}, quiet
    )
    assert plain["text"] == "no-mcp"  # type: ignore[index]


async def test_the_relay_refuses_a_wrong_token() -> None:
    import asyncio
    import json

    from mantle_device.mcp import ToolRelay

    async def never(tool: str, args: dict[str, object]) -> tuple[bool, str]:
        raise AssertionError("must not be called")

    async with ToolRelay(never) as relay:
        reader, writer = await asyncio.open_connection("127.0.0.1", relay.port)
        writer.write(json.dumps({"token": "guess", "tool": "memory.recall"}).encode() + b"\n")
        await writer.drain()
        assert await reader.readline() == b""
        writer.close()


async def test_relay_shutdown_drops_idle_clients_and_cancels_inflight_calls() -> None:
    import json

    from mantle_device.mcp import ToolRelay

    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def wait_for_gateway(tool: str, args: dict[str, object]) -> tuple[bool, str]:
        entered.set()
        try:
            await asyncio.Future[None]()
        finally:
            stopped.set()
        raise AssertionError

    async with asyncio.timeout(5):
        async with ToolRelay(wait_for_gateway) as relay:
            idle, idle_writer = await asyncio.open_connection("127.0.0.1", relay.port)
            busy, busy_writer = await asyncio.open_connection("127.0.0.1", relay.port)
            request = json.dumps({"token": relay.token, "tool": "memory.recall"}).encode()
            busy_writer.write(request + b"\n")
            await busy_writer.drain()
            await entered.wait()
        assert stopped.is_set()
        assert await busy.read() == b""
        assert await idle.read() == b""
        for writer in (busy_writer, idle_writer):
            writer.close()
            await writer.wait_closed()


async def test_device_discards_waiters_on_invalid_calls_and_cancelled_sends() -> None:
    from unittest.mock import AsyncMock

    from mantle_device.connection import _Wire

    socket = AsyncMock()
    wire = _Wire(socket)
    wire.calls_allowed = True
    with pytest.raises(ValueError):
        await wire.call(1, "!", {})
    assert not wire.calls
    socket.send.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await wire.call(1, "memory.recall", {})
    assert not wire.calls


@pytest.mark.parametrize("mcp", (True, False))
async def test_acp_picks_the_brief_after_loading_the_session(
    ops: Operations, tmp_path: Path, mcp: bool
) -> None:
    import json

    from mantle_device.acp import set_agent

    async def gateway(tool, args):
        raise AssertionError("No tool call expected")

    fake = Path(__file__).with_name("fake_acp_agent.py")
    set_agent(ops.directory, "fake", [sys.executable, str(fake)], mcp=mcp)
    work = tmp_path / "work"
    full = "Context from Mantle\nFirst brief"
    delta = "Context from Mantle\nNew fact"
    base = {"agent": "fake", "cwd": str(work), "allowed_root": str(work), "prompt": "inspect-brief"}
    for session, resumed in ((None, False), ("s-1", True), ("missing", False)):
        args = (
            base | {"brief": full}
            if session is None
            else base
            | {
                "session_id": session,
                "brief": delta,
                "fallback_brief": full,
            }
        )
        result = await ops.run("agent.run", args, _quiet, gateway)
        assert result["resumed"] is resumed
        data = json.loads(result["text"])
        selected = delta if resumed else full
        assert data["mcp"] is mcp
        if mcp:
            assert data["prompt"] == selected + "\n\ninspect-brief"
            assert data["file"] is None
        else:
            assert data["file"] == selected
            assert ".mantle/context.md" in data["prompt"] and selected not in data["prompt"]
        assert not (work / ".mantle/context.md").exists()
    with pytest.raises(OperationError, match="approved session"):
        await ops.run("agent.run", base | {"brief": full}, _quiet)
    with pytest.raises(OperationError, match="approved session"):
        await ops.run("agent.run", base | {"brief": full, "allowed_root": None}, _quiet, gateway)
    with pytest.raises(OperationError, match="Invalid session brief"):
        await ops.run("agent.run", base | {"brief": "文" * 12000}, _quiet, gateway)


def test_agent_file_context_does_not_overwrite_or_follow_links(
    ops: Operations, tmp_path: Path
) -> None:
    from mantle_device.brief import BriefUnavailable, brief_prompt

    work = (tmp_path / "work").resolve()
    folder = work / ".mantle"
    folder.mkdir()
    file = folder / "context.md"

    def provide():
        return brief_prompt(
            work,
            lambda raw: ops._inside(raw, must_exist=False, granted_root=str(work)),
            "task",
            "private",
            via_file=True,
        )

    file.write_text("original")
    with pytest.raises(BriefUnavailable), provide():
        pytest.fail("An existing file must block the handoff")
    assert file.read_text() == "original"
    file.unlink()
    with pytest.raises(asyncio.CancelledError), provide():
        assert file.read_text() == "private"
        with pytest.raises(BriefUnavailable), provide():
            pytest.fail("Concurrent use of the handoff file must fail")
        raise asyncio.CancelledError
    assert not file.exists() and folder.is_dir()
    if sys.platform != "win32":
        with provide():
            file.unlink()
            file.write_text("user replacement")
        assert file.read_text() == "user replacement"
        file.unlink()
        folder.rmdir()
        other = tmp_path / "outside"
        other.mkdir()
        folder.symlink_to(other, target_is_directory=True)
        with pytest.raises((BriefUnavailable, OperationError)), provide():
            pytest.fail("A link must never receive a brief")
        assert not (other / "context.md").exists()


async def test_incompatible_acp_version_cannot_receive_the_brief(
    ops: Operations, tmp_path: Path
) -> None:
    from mantle_device.acp import set_agent

    async def gateway(tool, args):
        raise AssertionError("No tool call expected")

    fake = Path(__file__).with_name("fake_acp_agent.py")
    set_agent(ops.directory, "fake", [sys.executable, str(fake), "--bad-version"], mcp=False)
    cwd = tmp_path / "work"
    args = {
        "agent": "fake",
        "cwd": str(cwd),
        "allowed_root": str(cwd),
        "prompt": "inspect-brief",
        "brief": "private",
    }
    with pytest.raises(OperationError, match="ACP version"):
        await ops.run("agent.run", args, _quiet, gateway)
    assert not (cwd / ".mantle").exists()


async def test_compute_job_executes_only_an_approved_argv(ops: Operations, tmp_path: Path) -> None:
    root = str(tmp_path / "work")
    args = {"cwd": root, "argv": [sys.executable, "-c", "print(41+1)"], "allowed_root": root}
    assert "jobs.v1" in ops.features()
    result = await ops.run("compute.job", args, _quiet)
    assert result["exit_code"] == 0 and result["stdout_tail"].strip() == "42"
    for change in (
        {"allowed_root": None},
        {"allowed_root": str(tmp_path / "elsewhere")},
        {"argv": []},
        {"command": "ignored"},
        {"env": {"ANY": "x"}},
        {"timeout_s": 0},
        {"container": "docker", "image": "example:latest"},
        {"container": "other"},
        {"image": "example@sha256:" + "0" * 64},
    ):
        with pytest.raises(OperationError):
            await ops.run("compute.job", {**args, **change}, _quiet)


def test_container_jobs_never_fall_back_or_pull(
    ops: Operations, tmp_path: Path, monkeypatch
) -> None:
    from mantle_device import jobs

    root = tmp_path / "work"
    args = {
        "argv": ["program", "--privileged"],
        "image": "art/test@sha256:" + "a" * 64,
        "container": "podman",
    }
    monkeypatch.setattr(jobs.shutil, "which", lambda name: None)
    with pytest.raises(OperationError):
        jobs.command(args, root)
    monkeypatch.setattr(jobs.shutil, "which", lambda name: str(tmp_path / name))
    with pytest.raises(OperationError):
        jobs.command(args, root / "extra,option")
    step = jobs.command(args, root)
    assert step.argv[-3:] == [args["image"], *args["argv"]]
    assert "--network=none" in step.argv and "--pull=never" in step.argv
    assert "--cap-drop=ALL" in step.argv and "--memory=2g" in step.argv
    assert step.name and step.name in step.argv


async def test_compute_job_large_lines_and_broken_stream(ops: Operations, tmp_path: Path) -> None:
    root = tmp_path / "work"
    args = {
        "cwd": str(root),
        "allowed_root": str(root),
        "argv": [sys.executable, "-c", "print('x'*200000+'end')"],
    }
    messages = []

    async def capture(level, message):
        messages.append(message)

    result = await ops.run("compute.job", args, capture)
    assert result["exit_code"] == 0 and result["stdout_tail"].strip().endswith("end")
    assert len(messages) == 1 and len(messages[0]) == 4000

    async def disconnected(level, message):
        raise ConnectionError

    code = "import time,pathlib; print('started',flush=True); time.sleep(1); pathlib.Path('orphan').touch()"
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(
            ops.run("compute.job", {**args, "argv": [sys.executable, "-c", code]}, disconnected), 5
        )
    await asyncio.sleep(1.2)
    assert not (root / "orphan").exists()


@pytest.mark.parametrize(
    ("enabled", "epoch", "allowed"), [(False, 1, False), (True, 0, False), (True, 1, True)]
)
async def test_compute_requires_negotiation_and_lease(
    ops: Operations, tmp_path: Path, enabled, epoch, allowed
) -> None:
    from mantle_device.connection import _invoke
    from mantle_protocol import InvokeFrame, InvokePayload, ProgressFrame, ResultFrame

    sent = []

    class Wire:
        jobs_v1 = enabled
        journal = None

        async def send(self, frame):
            sent.append(frame)

    root = tmp_path / "work"
    argv = [
        sys.executable,
        "-c",
        "import pathlib; pathlib.Path('ran').touch(); print('private-output')",
    ]
    args = {"cwd": str(root), "allowed_root": str(root), "argv": argv}
    frame = InvokeFrame(
        id=37,
        p=InvokePayload(
            op="compute.job",
            args=args,
            run_id="01900000-0000-7000-8000-000000000777",
            lease_epoch=epoch,
        ),
    )
    await _invoke(Wire(), ops, frame)
    assert (root / "ran").exists() == allowed
    assert all(item.re == 37 for item in sent)
    assert isinstance(sent[-1], ResultFrame) and sent[-1].p.ok == allowed
    assert "private-output" not in str(sent)
    if allowed:
        assert [f.p.percent for f in sent if isinstance(f, ProgressFrame)] == [0, 100]
        assert sent[-1].p.data["exit_code"] == 0
    else:
        assert len(sent) == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_settings_made_before_enrollment_leave_a_private_directory(tmp_path: Path) -> None:
    from mantle_device.storage import prepare_directory

    for name, args in {
        "agent": ["agent", "add", "claude", "--", "true"],
        "allow": ["allow", str(tmp_path)],
    }.items():
        directory = tmp_path / name
        assert main(["--config-dir", str(directory), "device", *args]) == 0
        prepare_directory(directory)
