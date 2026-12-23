"""The device lists an agent's models and runs a turn with the one its owner chose."""

import json
import sys
from pathlib import Path

import pytest
from mantle_device.acp import set_agent
from mantle_device.features import AGENT_MODELS, FEATURES
from mantle_device.files import set_allowed
from mantle_device.operations import OperationError, Operations

# MODE: "options" (config options), "old" (models and session/set_model) or "none".
AGENT = """
import json, sys
mode, seen = sys.argv[1], sys.argv[2]
now = {"model": "opus", "effort": "default"}
LEVELS = {"opus": ["default", "low", "max"], "haiku": []}
def options():
    levels = LEVELS[now["model"]]
    if now["effort"] not in levels: now["effort"] = "default"
    row = lambda v: {"value": v, "name": v.title(), "description": "About " + v}
    out = [{"id": "m", "category": "model", "type": "select", "currentValue": now["model"],
            "options": [{"group": "g", "name": "G", "options": [row("opus")]}, row("haiku"), {"value": 7}]},
           {"id": "x", "category": "mode", "currentValue": "auto", "options": [row("auto")]}]
    if levels: out.append({"id": "e", "category": "thought_level", "currentValue": now["effort"],
                           "options": [row(v) for v in levels]})
    return out
for line in sys.stdin:
    m = json.loads(line)
    name, p = m.get("method"), m.get("params")
    with open(seen, "a") as f: f.write(json.dumps([name, p]) + "\\n")
    r, bad = {}, None
    if name == "initialize": r = {"protocolVersion": 1, "agentCapabilities": {}}
    elif name == "session/new":
        r = {"sessionId": "s"}
        if mode == "options": r["configOptions"] = options()
        if mode == "old": r["models"] = {"currentModelId": "a", "availableModels": [
            {"modelId": "a", "name": "A"}, {"modelId": "b", "name": "B", "description": "bee"}]}
    elif name == "session/set_config_option":
        key = {"m": "model", "e": "effort"}[p["configId"]]
        if key == "model" and p["value"] not in LEVELS: bad = {"code": -32602, "message": "Invalid value"}
        else:
            now[key] = p["value"]
            r = {"configOptions": options()}
    elif name == "session/prompt": r = {"stopReason": "end_turn"}
    print(json.dumps({"id": m["id"], **({"error": bad} if bad else {"result": r})}), flush=True)
"""


async def quiet(_level: str, _text: str) -> None: ...


def ready(tmp_path: Path, mode: str) -> tuple[Operations, Path, Path]:
    script, seen = tmp_path / "agent.py", tmp_path / "seen"
    script.write_text(AGENT, "utf-8")
    config, work = tmp_path / "config", tmp_path / "work"
    config.mkdir()
    work.mkdir()
    set_allowed(config, [work])
    set_agent(config, "claude", [sys.executable, str(script), mode, str(seen)])
    return Operations(config), seen, work


def calls(seen: Path) -> list[tuple[str, dict[str, object]]]:
    return [tuple(json.loads(line)) for line in seen.read_text("utf-8").splitlines()]


async def test_models_come_with_the_levels_each_one_has(tmp_path: Path) -> None:
    operations, seen, _ = ready(tmp_path, "options")
    found = await operations.run("agent.models", {"agent": "claude"}, quiet)
    assert isinstance(found, dict)
    assert (found["supported"], found["current"], found["effort"]) == (True, "opus", "default")
    opus, haiku = found["models"]
    assert (opus["id"], opus["name"], opus["about"]) == ("opus", "Opus", "About opus")
    assert [e["id"] for e in opus["efforts"]] == ["default", "low", "max"]
    assert haiku["id"] == "haiku" and haiku["efforts"] == []
    assert "session/prompt" not in [name for name, _ in calls(seen)]
    assert AGENT_MODELS in FEATURES


async def test_older_and_silent_agents(tmp_path: Path) -> None:
    for mode in ("old", "none"):
        (tmp_path / mode).mkdir()
        operations, _, _ = ready(tmp_path / mode, mode)
        found = await operations.run("agent.models", {"agent": "claude"}, quiet)
        assert isinstance(found, dict)
        if mode == "none":
            assert found == {"supported": False, "models": []}
        else:
            assert [(m["id"], m["efforts"]) for m in found["models"]] == [("a", None), ("b", None)]


async def test_a_turn_uses_the_chosen_model_before_the_prompt(tmp_path: Path) -> None:
    operations, seen, work = ready(tmp_path, "options")
    args = {"agent": "claude", "cwd": str(work), "prompt": "hi"}
    await operations.run("agent.run", args, quiet)
    assert [name for name, _ in calls(seen)] == ["initialize", "session/new", "session/prompt"]

    seen.unlink()
    await operations.run("agent.run", args | {"model": "opus", "effort": "max"}, quiet)
    asked = calls(seen)
    assert [name for name, _ in asked][-2:] == ["session/set_config_option", "session/prompt"]
    assert asked[-2][1] == {"sessionId": "s", "configId": "e", "value": "max"}

    # A model without that level keeps its own.
    seen.unlink()
    await operations.run("agent.run", args | {"model": "haiku", "effort": "max"}, quiet)
    sets = [p["value"] for name, p in calls(seen) if name == "session/set_config_option"]
    assert sets == ["haiku"]


async def test_a_model_that_is_gone_is_not_replaced_silently(tmp_path: Path) -> None:
    operations, seen, work = ready(tmp_path, "options")
    args = {"agent": "claude", "cwd": str(work), "prompt": "hi"}
    with pytest.raises(OperationError, match="没有模型 retired"):
        await operations.run("agent.run", args | {"model": "retired"}, quiet)
    assert "session/prompt" not in [name for name, _ in calls(seen)]
    for bad in ("", "two words", 5, "x" * 121):
        with pytest.raises(OperationError) as refused:
            await operations.run("agent.run", args | {"model": bad}, quiet)
        assert refused.value.code == "validation_failed"

    (tmp_path / "old").mkdir()
    operations, seen, work = ready(tmp_path / "old", "old")
    await operations.run(
        "agent.run", {"agent": "claude", "cwd": str(work), "prompt": "hi", "model": "b"}, quiet
    )
    assert ["session/set_model", {"sessionId": "s", "modelId": "b"}] in [
        list(c) for c in calls(seen)
    ]
