"""The device asks a local agent for its plan usage without sending it a prompt."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mantle_device import quota
from mantle_device.acp import set_agent
from mantle_device.features import AGENT_QUOTA, FEATURES
from mantle_device.operations import OperationError, Operations, set_allowed

# A stand-in agent: MODE says how it answers, SEEN records what it was asked.
AGENT = """
import json, sys
mode, seen = sys.argv[1], sys.argv[2]
opened = False
for line in sys.stdin:
    m = json.loads(line)
    with open(seen, "a") as f: f.write(m["method"] + "\\n")
    if m["method"] == "initialize":
        able = {} if mode == "none" else {"quota": {}}
        r = {"protocolVersion": 1, "agentCapabilities": able}
    elif m["method"] == "session/new":
        opened = True
        r = {"sessionId": "s"}
    elif mode == "silent":
        continue
    elif mode == "error":
        print(json.dumps({"id": m["id"], "error": {"code": -32000, "message": "Sign in"}}), flush=True)
        continue
    elif mode == "session" and not opened:
        r = {"pools": []}
    else:
        meter = {"meterId": "five_hour", "label": "5-hour limit", "window": "PT5H", "usedPercent": 94.4,
                 "resetsAt": "2026-12-22T13:50:00Z", "account": "someone@example.com"}
        r = {"pools": [{"poolId": "plan", "label": "Plan", "state": "available", "meters": [meter, 7]}, 3],
             "email": "someone@example.com"}
    print(json.dumps({"id": m["id"], "result": r}), flush=True)
"""


def ready(tmp_path: Path, mode: str) -> tuple[Operations, Path]:
    script, seen = tmp_path / "agent.py", tmp_path / "seen"
    script.write_text(AGENT, "utf-8")
    config = tmp_path / "config"
    config.mkdir()
    set_agent(config, "claude", [sys.executable, str(script), mode, str(seen)])
    return Operations(config), seen


async def ask(operations: Operations, agent: str = "claude") -> object:
    return await operations.run("agent.quota", {"agent": agent}, lambda *_: None)  # type: ignore[arg-type]


@pytest.mark.parametrize("mode", ["direct", "session"])
async def test_quota_is_read_without_a_prompt(tmp_path: Path, mode: str) -> None:
    operations, seen = ready(tmp_path, mode)
    found = await ask(operations)
    assert isinstance(found, dict) and found["supported"] is True
    (pool,) = found["pools"]
    (meter,) = pool["meters"]
    assert (pool["label"], meter["usedPercent"], meter["window"]) == ("Plan", 94.4, "PT5H")
    assert "example.com" not in json.dumps(found)
    asked = seen.read_text("utf-8").split()
    assert "session/prompt" not in asked
    assert ("session/new" in asked) is (mode == "session")
    assert AGENT_QUOTA in FEATURES


@pytest.mark.skipif(sys.platform != "win32", reason="Windows npm shim")
async def test_default_codex_quota_starts_npx_through_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    operations, seen = ready(tmp_path, "direct")
    npm, binaries = tmp_path / "npm", tmp_path / "node"
    entry_point = npm / "node_modules" / "npm" / "bin" / "npx-cli.js"
    entry_point.parent.mkdir(parents=True)
    entry_point.touch()
    (npm / "npx.cmd").touch()
    binaries.mkdir()
    node = binaries / "node.exe"
    node.touch()
    monkeypatch.setenv("PATH", os.pathsep.join((str(npm), str(binaries), os.environ["PATH"])))

    spawn = asyncio.create_subprocess_exec

    async def start(*command: str, **options: object) -> asyncio.subprocess.Process:
        assert command == (str(node), str(entry_point), "-y", "@agentclientprotocol/codex-acp")
        return await spawn(
            sys.executable, str(tmp_path / "agent.py"), "direct", str(seen), **options
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    report = await ask(operations, "codex")
    assert isinstance(report, dict) and report["supported"] is True
    assert seen.read_text("utf-8").split() == ["initialize", "quota/status"]


async def test_an_agent_without_quota_says_so(tmp_path: Path) -> None:
    operations, seen = ready(tmp_path, "none")
    assert await ask(operations) == {"supported": False, "pools": []}
    assert seen.read_text("utf-8").split() == ["initialize"]


async def test_a_command_that_needs_the_owners_folder_is_asked_again_there(tmp_path: Path) -> None:
    operations, seen = ready(tmp_path, "direct")
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "agent.py").rename(work / "agent.py")
    set_agent(operations.directory, "claude", [sys.executable, "agent.py", "direct", str(seen)])
    with pytest.raises(OperationError) as failed:  # No folder is allowed, so none is tried.
        await ask(operations)
    assert failed.value.code == "agent_exited"
    set_allowed(operations.directory, [tmp_path])
    with pytest.raises(OperationError):
        await ask(operations)
    asked = {"agent": "claude", "cwd": str(work)}
    found = await operations.run("agent.quota", asked, lambda *_: None)  # type: ignore[arg-type]
    assert isinstance(found, dict) and found["supported"] is True
    assert "session/prompt" not in seen.read_text("utf-8")
    set_allowed(operations.directory, [tmp_path / "config"])
    with pytest.raises(OperationError):  # A folder that is not allowed is never used.
        await operations.run("agent.quota", asked, lambda *_: None)  # type: ignore[arg-type]


async def test_failures_are_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    operations, _ = ready(tmp_path, "error")
    with pytest.raises(OperationError) as failed:
        await ask(operations)
    assert failed.value.code == "agent_error"
    with pytest.raises(OperationError) as missing:
        await ask(operations, "nobody")
    assert missing.value.code == "not_found"
    with pytest.raises(quota.AgentError) as slow:
        await quota.read_quota(
            [sys.executable, str(tmp_path / "agent.py"), "silent", str(tmp_path / "seen")],
            timeout=1.5,
        )
    assert slow.value.code == "timeout"
