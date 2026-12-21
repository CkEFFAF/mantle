"""In-process MCP refresh checks. All relay calls and poll ticks are scripted."""

import asyncio
import json
from collections.abc import Iterator
from io import BytesIO
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from mantle_device import mcp

INIT = {"id": 1, "method": "initialize"}
READY = {"method": "notifications/initialized"}
LIST = {"id": 2, "method": "tools/list"}
LEGACY = {"name": "memory.recall", "description": "Recall", "inputSchema": {}}
SKILL = {"name": "mantle.skill.load", "inputSchema": {"type": "object"}}
PLUGIN = {"name": "mantle.connector.custom.lookup"}
DUTY = {"name": "mantle.learning.write_section"}


def client(*tools: dict) -> Mock:
    relay = Mock(spec=mcp._RelayClient)
    relay.call.return_value = (True, json.dumps(tools))
    return relay


def initialized(relay: Mock) -> mcp._Watch:
    watch = mcp._Watch()
    answer = json.loads(mcp.handle(relay, INIT, watch))
    assert answer["result"]["capabilities"]["tools"] == {"listChanged": True}
    assert mcp.handle(relay, READY, watch) is None
    mcp.handle(relay, LIST, watch)
    return watch


def test_legacy_client_can_list_without_polling_and_calls_always_reach_gateway() -> None:
    watch = mcp._Watch()
    relay = client(LEGACY, {"name": "agent.permission"}, {"name": "mantle.agent.permission"})
    probe = Mock()
    mcp.handle(relay, READY, watch)  # Out of order, no effect.
    mcp.handle(relay, INIT, watch)
    answer = json.loads(mcp.handle(relay, LIST, watch))
    assert answer["result"] == {"tools": [LEGACY]}
    assert not watch.changed(probe)
    probe.assert_not_called()
    relay.call.return_value = False, "Operation closed"
    result = mcp.handle(
        relay, {"method": "tools/call", "id": 3, "params": {"name": LEGACY["name"]}}, watch
    )
    assert json.loads(result)["result"]["isError"]
    assert json.loads(mcp.handle(relay, LIST, watch))["result"] == {"tools": []}
    assert relay.call.call_args_list == [
        call("mantle.tools", {}),
        call("memory.recall", {}),
        call("mantle.tools", {}),
    ]


def test_bound_connector_alias_round_trip_and_revoked_catalog_without_a_device() -> None:
    alias = "mantle.connector.t" + "0a" * 16
    tool = {"name": alias, "inputSchema": {"type": "object", "additionalProperties": True}}
    relay = client(tool)
    watch = initialized(relay)
    assert json.loads(mcp.handle(relay, LIST, watch))["result"]["tools"] == [tool]
    args = {"item": "fixture"}
    request = {"method": "tools/call", "id": 7, "params": {"name": alias, "arguments": args}}
    relay.call.return_value = True, "isolated facts"
    reply = json.loads(mcp.handle(relay, request, watch))
    assert reply["result"]["content"] == [{"type": "text", "text": "isolated facts"}]
    relay.call.assert_called_with(alias, args)
    assert watch.changed(lambda: client())
    assert json.loads(mcp.handle(client(), LIST, watch))["result"]["tools"] == []
    relay.call.return_value = False, "External tool unavailable"
    assert json.loads(mcp.handle(relay, request, watch))["result"]["isError"]


def test_watch_is_per_session_and_compares_tool_definitions_independent_of_order() -> None:
    a = initialized(client(LEGACY, SKILL))
    b = initialized(client(DUTY))
    assert not a.changed(lambda: client(SKILL, LEGACY))
    assert a.changed(lambda: client(LEGACY, SKILL, PLUGIN))
    assert a.changed(lambda: client(LEGACY, SKILL | {"inputSchema": {}}, PLUGIN))
    assert a.changed(lambda: client(SKILL))
    assert not b.changed(lambda: client(DUTY))
    assert not a.changed(lambda: client(SKILL))
    mcp.handle(client(), INIT, a)
    mcp.handle(client(), READY, a)
    probe = Mock()
    assert not a.changed(probe)  # Reinitialization needs a fresh list.
    probe.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [TimeoutError(), (False, "private"), (True, "bad json"), (True, "[{}]"), (True, "null")],
)
def test_failed_poll_invalidates_once_and_can_recover(failure: object) -> None:
    watch = initialized(client(DUTY))
    probe = client()
    if isinstance(failure, Exception):
        probe.call.side_effect = failure
    else:
        probe.call.return_value = failure
    assert watch.changed(lambda: probe)
    assert not watch.changed(lambda: probe)
    assert probe.close.call_count == 2
    assert watch.changed(lambda: client(DUTY))


def test_stdio_sends_only_an_invalidation_then_relists_and_closes(monkeypatch) -> None:
    relay = client(LEGACY)
    probe = client(SKILL)
    factory = Mock(side_effect=[relay, probe])
    monkeypatch.setattr(mcp, "_RelayClient", factory)
    monkeypatch.setenv(mcp.PORT_ENV, "1234")
    monkeypatch.setenv(mcp.TOKEN_ENV, "per-session")
    wake = Event()
    done = Event()
    stopped = Event()

    def wait(timeout: float) -> bool:
        assert timeout == mcp.POLL_SECONDS
        if not wake.wait(3):
            return True
        wake.clear()
        return stopped.is_set()

    def stop() -> None:
        stopped.set()
        wake.set()

    monkeypatch.setattr(
        mcp, "Event", lambda: SimpleNamespace(set=stop, wait=wait, is_set=stopped.is_set)
    )
    out = BytesIO()

    def record(frame: bytes) -> None:
        out.write(frame)
        if frame == mcp.LIST_CHANGED:
            done.set()

    def lines() -> Iterator[bytes]:
        for request in (INIT, READY, LIST):
            yield json.dumps(request).encode()
        wake.set()
        assert done.wait(3)
        relay.call.return_value = True, json.dumps([DUTY])
        yield json.dumps(LIST).encode()

    monkeypatch.setattr(mcp, "_write", record)
    monkeypatch.setattr(mcp, "sys", SimpleNamespace(stdin=SimpleNamespace(buffer=lines())))
    mcp.main()
    assert stopped.is_set()
    assert factory.call_args_list == [
        call(1234, "per-session"),
        call(1234, "per-session", timeout=mcp.CATALOG_TIMEOUT + 1),
    ]
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    assert len(frames) == 4
    assert frames[1]["result"] == {"tools": [LEGACY]}
    assert frames[2] == {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
    assert frames[3]["result"] == {"tools": [DUTY]}
    probe.call.assert_called_once_with("mantle.tools", {})
    probe.close.assert_called_once()
    relay.close.assert_called_once()


async def test_slow_catalog_times_out_without_poisoning_the_next_call(monkeypatch) -> None:
    # No sockets: feed two calls on one in-memory session, simulating an unresponsive catalog.
    monkeypatch.setattr(mcp, "CATALOG_TIMEOUT", 0)
    cancelled = Event()

    async def gateway(tool: str, args: dict) -> tuple[bool, str]:
        if tool == mcp.CATALOG:
            try:
                await asyncio.sleep(0)
            finally:
                cancelled.set()
            pytest.fail("Catalog deadline was ignored")
        await asyncio.sleep(0)
        return True, "static tool result"

    relay = mcp.ToolRelay(gateway)
    reader = asyncio.StreamReader()
    for tool in (mcp.CATALOG, LEGACY["name"]):
        reader.feed_data(json.dumps({"tool": tool, "token": relay.token}).encode() + b"\n")
    reader.feed_eof()
    writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
    await relay._serve(reader, writer)
    assert cancelled.is_set()
    assert [json.loads(frame.args[0]) for frame in writer.write.call_args_list] == [
        {"ok": False, "error": "The tool call did not reach Mantle"},
        {"ok": True, "content": "static tool result"},
    ]
    writer.close.assert_called_once()
    writer.wait_closed.assert_awaited_once()
