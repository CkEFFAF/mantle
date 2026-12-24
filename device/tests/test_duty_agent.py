"""A duty turn rejects all ACP filesystem and elevation requests."""

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from mantle_device.acp import set_agent
from mantle_device.operations import OperationError, Operations, set_allowed


async def test_fresh_duty_turn_only_exposes_mcp_and_discards_agent_logs(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    target = work / "draft.txt"
    target.write_text("original", encoding="utf-8")
    set_allowed(config, [work])
    ops = Operations(config)
    assert "duty.v1" in ops.features()
    command = [sys.executable, str(Path(__file__).with_name("fake_acp_agent.py"))]
    set_agent(config, "fake", command)
    emit = AsyncMock()
    call = AsyncMock()
    args = {
        "agent": "fake",
        "duty": True,
        "cwd": str(work),
        "allowed_root": str(work),
        "prompt": f"duty|{target}",
    }
    result = await ops.run("agent.run", args, emit, call)
    assert isinstance(result, dict)
    assert set(result) == {"text", "stop_reason"}
    assert result["stop_reason"] == "end_turn"
    assert json.loads(result["text"]) == {
        "permission": "no",
        "read_denied": True,
        "write_denied": True,
        "mcp": True,
    }
    assert target.read_text(encoding="utf-8") == "original"
    call.assert_not_awaited()
    emit.assert_not_awaited()
    for extra in (
        {"session_id": "old"},
        {"brief": "x"},
        {"session_key": "abc"},
        {"allowed_root": None},
    ):
        with pytest.raises(OperationError):
            await ops.run("agent.run", {**args, **extra}, emit, call)
    with pytest.raises(OperationError):
        await ops.run("agent.run", args, emit)
    set_agent(config, "fake", command, mcp=False)
    with pytest.raises(OperationError):
        await ops.run("agent.run", args, emit, call)


async def test_a_web_duty_runs_in_an_empty_folder_with_web_tools_only(tmp_path: Path) -> None:
    config, work = tmp_path / "config", tmp_path / "work"
    config.mkdir()
    work.mkdir()
    (work / "private.txt").write_text("private", encoding="utf-8")
    set_allowed(config, [work])
    ops = Operations(config)
    assert "duty.web.v1" in ops.features()
    set_agent(config, "fake", [sys.executable, str(Path(__file__).with_name("fake_acp_agent.py"))])
    args = {
        "agent": "fake",
        "duty": True,
        "cwd": str(work),
        "allowed_root": str(work),
        "prompt": f"duty|{work / 'private.txt'}|session",
    }
    emit, call = AsyncMock(), AsyncMock()

    async def session(**extra: object) -> dict[str, object]:
        result = await ops.run("agent.run", {**args, **extra}, emit, call)
        assert isinstance(result, dict)
        return json.loads(str(result["text"]))

    # A chosen model is part of a duty too. This agent offers none, and says so.
    with pytest.raises(OperationError, match="模型"):
        await session(model="opus")
    plain = await session()
    assert plain["meta"] is None and plain["cwd"] == str(work)
    web = await session(web=True)
    assert web["files"] == [] and not Path(str(web["cwd"])).exists()
    assert not str(web["cwd"]).startswith(str(work))
    assert web["meta"] == {
        "claudeCode": {
            "options": {
                "tools": ["WebSearch", "WebFetch"],
                "allowedTools": ["WebSearch", "WebFetch", "mcp__mantle"],
            }
        }
    }
    assert (web["permission"], web["read_denied"], web["write_denied"]) == ("no", True, True)
