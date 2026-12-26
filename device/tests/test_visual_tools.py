"""MCP authoring stays on the device. No web server or model is involved."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call

import pytest
from mantle_device import mcp
from mantle_device import visual_tools as local
from mantle_device.acp import set_agent
from mantle_device.operations import Operations, set_allowed

WRITE = {"name": local.WRITE, "inputSchema": {"type": "object", "required": ["spec", "space_id"]}}
GRAPH = {"name": "mantle.learning.graph", "inputSchema": {"type": "object"}}
TOOLS = (True, json.dumps([GRAPH, WRITE]))
LIST = {"id": 1, "method": "tools/list"}
SPEC = {
    "components": [{"id": "c", "type": "tokens", "items": ["甲", "乙"]}],
    "steps": [{"say": "甲"}, {"say": "乙"}],
}


def invoke(relay: Mock, op: str, args: dict) -> dict:
    reply = mcp.handle(
        relay,
        {"id": 2, "method": "tools/call", "params": {"name": local.PREFIX + op, "arguments": args}},
    )
    return json.loads(reply)["result"]


def test_only_the_live_duty_can_offer_and_call_previews(monkeypatch):
    monkeypatch.setattr(local.browser, "usable", lambda: Path("/browser"))
    relay = Mock(spec=mcp._RelayClient)
    relay.call.return_value = TOOLS
    watch = mcp._Watch(initialized=True, ready=True)
    listed = json.loads(mcp.handle(relay, LIST, watch))["result"]["tools"]
    tools = {row["name"]: row["inputSchema"] for row in listed}
    assert set(tools) == {local.WRITE, GRAPH["name"], *local.NAMES}
    assert tools[local.SUBMIT] == WRITE["inputSchema"]
    # A stale catalog, unrelated learning grant, or forged local alias cannot opt in.
    relay.call.return_value = True, json.dumps([GRAPH, {"name": local.SUBMIT}])
    preview = Mock()
    monkeypatch.setattr(local, "preview", preview)
    for op in ("ids", "sheet", "check", "render", "snapshot", "submit"):
        result = invoke(relay, op, {"spec": SPEC})
        assert result["isError"]
    preview.assert_not_called()
    assert watch.changed(lambda: relay)
    assert watch.last == {GRAPH["name"]: GRAPH}
    assert all(c == call(mcp.CATALOG, {}) for c in relay.call.call_args_list)


def test_revocation_during_preview_withholds_output(monkeypatch):
    relay = Mock(spec=mcp._RelayClient)
    relay.call.side_effect = [TOOLS, (True, "[]")]
    preview = Mock(return_value="sensitive")
    monkeypatch.setattr(local, "preview", preview)
    result = invoke(relay, "render", {"spec": SPEC})
    assert result["isError"] and "sensitive" not in str(result)
    preview.assert_called_once()
    assert relay.call.call_args_list == [call(mcp.CATALOG, {}), call(mcp.CATALOG, {})]


def test_pictures_need_a_browser_and_a_live_duty(monkeypatch):
    relay = Mock(spec=mcp._RelayClient)
    relay.call.return_value = TOOLS
    monkeypatch.setattr(local.browser, "usable", lambda: None)
    names = {t["name"] for t in json.loads(mcp.handle(relay, LIST))["result"]["tools"]}
    assert local.SNAPSHOT not in names and local.PREFIX + "sheet" in names
    assert invoke(relay, "snapshot", {"spec": SPEC})["isError"]
    # A duty that ended while the browser was at work gets nothing.
    monkeypatch.setattr(local.browser, "usable", lambda: Path("/browser"))
    picture = Mock(return_value=b"secret-picture")
    monkeypatch.setattr(local.browser, "picture", picture)
    relay.call.side_effect = [TOOLS, (True, "[]")]
    result = invoke(relay, "snapshot", {"spec": SPEC})
    assert result["isError"] and [c["type"] for c in result["content"]] == ["text"]
    relay.call.side_effect = None
    shown = invoke(relay, "snapshot", {"spec": SPEC})
    assert not shown["isError"] and [c["type"] for c in shown["content"]] == ["text", "image"]
    program, svg, width, height = picture.call_args.args
    assert program == Path("/browser") and svg.startswith("<svg ") and "乙" in svg
    assert 0 < width < 1200 and 0 < height < 1200


def test_a_browser_in_the_project_is_never_started(tmp_path, monkeypatch):
    tool = tmp_path / "google-chrome"
    tool.write_text("untrusted")
    tool.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    assert local.browser.find() == tool
    monkeypatch.chdir(tmp_path)
    assert local.browser.find() is None
    monkeypatch.setenv("PATH", ".")
    assert local.browser.find() is None


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the browser")
def test_the_browser_gets_no_network_scripts_secrets_or_profile(tmp_path, monkeypatch):
    monkeypatch.setenv(mcp.TOKEN_ENV, "private")
    log = tmp_path / "log"
    tool = tmp_path / "browser"
    tool.write_text(
        f"""#!/bin/sh
env > {log}; echo "$@" >> {log}
for last; do :; done
cat "${{last#file://}}" >> {log}
for a; do case $a in --screenshot=*) printf '\\211PNG\\r\\n\\032\\n' > "${{a#*=}}";; esac; done
sleep 30 &
"""
    )
    tool.chmod(0o700)
    assert local.browser.picture(tool, "<svg/>", 40, 30) == b"\x89PNG\r\n\x1a\n"
    seen = log.read_text()
    assert "private" not in seen and mcp.TOKEN_ENV not in seen
    assert "MAP * ~NOTFOUND" in seen and "default-src 'none'" in seen
    profile = seen.split("--user-data-dir=")[1].split()[0]
    assert "mantle-look-" in profile and not Path(profile).parent.exists()
    tool.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(OSError):
        local.browser.picture(tool, "<svg/>", 40, 30)


def test_own_animations_and_references_can_be_previewed_and_nothing_active():
    def show(inner: str) -> str:
        markup = f'<svg viewBox="0 0 40 40">{inner}</svg>'
        part = {"id": "pic", "type": "svg", "markup": markup}
        spec = {"components": [part], "steps": [{"say": "甲"}]}
        return local.preview(local.PREFIX + "render", {"spec": spec})

    blink = '<animate attributeName="opacity" values="0;1" dur="1s" repeatCount="indefinite"/>'
    assert "<animate " in show(f'<circle id="dot" r="4">{blink}</circle><use href="#dot" x="9"/>')
    for bad in (
        '<use href="https://private/#a"/>',
        '<use href="//private#a"/>',
        '<path href="#a"/>',
        '<circle r="4"><animate attributeName="href" values="#a"/></circle>',
        '<circle r="4"><animate attributeName="onclick" values="a"/></circle>',
        '<circle r="4"><animate attributeName="fill" values="url(//private)"/></circle>',
        '<set attributeName="x" to="1"/>',
        "<script>1</script>",
    ):
        with pytest.raises((ValueError, subprocess.SubprocessError)):
            show(bad)


def test_missing_node_does_not_remove_gateway_tools(monkeypatch):
    monkeypatch.setenv("PATH", "")
    relay = Mock(spec=mcp._RelayClient)
    relay.call.return_value = TOOLS
    assert json.loads(mcp.handle(relay, LIST))["result"]["tools"] == [GRAPH, WRITE]
    assert invoke(relay, "submit", {"spec": SPEC})["isError"]
    relay.call.return_value = (True, "graph")
    reply = mcp.handle(relay, {"id": 2, "method": "tools/call", "params": {"name": GRAPH["name"]}})
    assert not json.loads(reply)["result"]["isError"]
    relay.call.assert_called_with(GRAPH["name"], {})


def test_no_current_directory_node_resolution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("node", "node.exe", "node.cmd"):
        path = tmp_path / name
        path.write_text("untrusted")
        path.chmod(0o700)
    with pytest.raises(FileNotFoundError):
        local._node()


def test_invalid_inputs_and_worker_failures_never_fall_back_or_echo(monkeypatch):
    relay = Mock(spec=mcp._RelayClient)
    relay.call.return_value = TOOLS
    assert local._probe(local._node())
    runner = Mock(side_effect=subprocess.TimeoutExpired("private", 4))
    monkeypatch.setattr(local, "_run", runner)
    for payload in [
        {"spec": {"code": "private"}},
        {"spec": {"__proto__": "private"}},
        {"spec": {"key": "x" * 150000}},
        {"spec": {"src": "asset:private"}},
        {"spec": SPEC, "step": True},
        {"spec": SPEC, "params": {"x": float("inf")}},
        {"spec": SPEC, "output": "private"},
        {"spec": {"components": [{"type": "svg", "markup": '<svg onload="private"/>'}]}},
        {
            "spec": {
                "components": [
                    {"type": "svg", "markup": '<svg><use href="&#x68;ttps://private"/></svg>'}
                ]
            }
        },
    ]:
        result = invoke(relay, "render", payload)
        assert result["isError"] and "private" not in str(result)
    runner.assert_not_called()
    assert invoke(relay, "render", {"spec": SPEC})["isError"]
    runner.assert_called_once()
    runner.side_effect = None
    for value in (
        "<svg><script>private</script></svg>",
        '<svg><path style="fill:url(//private)" /></svg>',
    ):
        runner.return_value = value
        result = invoke(relay, "sheet", {"spec": SPEC})
        assert result["isError"] and "private" not in str(result)
    assert all(c == call(mcp.CATALOG, {}) for c in relay.call.call_args_list)


def test_worker_returns_structured_issues_and_isolated_preview(monkeypatch):
    # Host-injected JS settings and the MCP token cannot reach the subprocess.
    monkeypatch.setenv("NODE_OPTIONS", "--require=untrusted-module")
    monkeypatch.setenv(mcp.TOKEN_ENV, "private")
    code = local.PREFIX
    assert local._probe(local._node())
    bad = {**SPEC, "steps": [{"say": "检查", "hi": ["private"]}]}
    raw = local.preview(code + "check", {"spec": bad})
    issues = json.loads(raw)
    assert "private" not in raw and any(
        r["code"] == "missing_id" and r["level"] == "error" and r["path"] == "steps[0].hi[0]"
        for r in issues
    )
    assert all(set(r) == {"level", "code", "path", "message", "hint"} for r in issues)
    assert "甲" in local.preview(code + "render", {"spec": SPEC, "step": 0, "params": {"x": 1}})
    assert "乙" in local.preview(code + "sheet", {"spec": SPEC})
    assert (
        json.loads(local.preview(code + "ids", {"spec": SPEC}))["elements"][0]["component"] == "c"
    )
    with pytest.raises(ValueError):
        local.preview(code + "ids", {"recipe": "constructor", "data": {}})


async def test_duty_acp_recipe_check_contact_sheet_and_submission(tmp_path: Path):
    config = tmp_path / "config"
    work = tmp_path / "work"
    config.mkdir()
    work.mkdir()
    set_allowed(config, [work])
    command = [sys.executable, str(Path(__file__).with_name("fake_acp_agent.py"))]
    set_agent(config, "fake", command)
    sent = []

    async def gateway(name, args):
        sent.append((name, args))
        if name == mcp.CATALOG:
            return TOOLS
        return name == local.WRITE, "candidate received"

    result = await Operations(config).run(
        "agent.run",
        {
            "agent": "fake",
            "duty": True,
            "cwd": str(work),
            "allowed_root": str(work),
            "prompt": "mcp|visual",
            "timeout_s": 20,
        },
        AsyncMock(),
        gateway,
    )
    assert result == {"text": "candidate received", "stop_reason": "end_turn"}
    assert sent[:-1] == [(mcp.CATALOG, {})] * 10
    name, draft = sent[-1]
    assert name == local.WRITE
    assert draft["title"] == "排序流程" and draft["spec"]["components"][0]["type"] == "flowbox"
    assert draft["explanation"]["steps"] == ["提取", "排序"]


@pytest.mark.parametrize("name", [local.PREFIX + "diff", "mantle.learning.asset.put"])
def test_unsupported_media_is_not_advertised_or_forwarded(name):
    relay = Mock(spec=mcp._RelayClient)
    relay.call.return_value = True, json.dumps([GRAPH, {"name": name}])
    assert json.loads(mcp.handle(relay, LIST))["result"]["tools"] == [GRAPH]
    reply = mcp.handle(
        relay,
        {
            "id": 2,
            "method": "tools/call",
            "params": {"name": name, "arguments": {"data": "private"}},
        },
    )
    assert json.loads(reply)["result"]["isError"]
    relay.call.assert_called_once_with(mcp.CATALOG, {})
