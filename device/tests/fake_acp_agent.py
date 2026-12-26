"""A minimal ACP agent for tests: it asks permission, writes and reads a file, then answers."""

import json
import os
import subprocess
import sys
from itertools import count
from pathlib import Path

ids = count(100)
servers: list[dict[str, object]] = []
opened: dict[str, object] = {}


def use_mantle_tools(*, remember: bool = False, visual: bool = False) -> str:
    """Start the MCP server Mantle handed us and call one tool, as a real agent would."""
    if not servers:
        return "no-mcp"
    spec = servers[0]
    env = {**os.environ, **{e["name"]: e["value"] for e in spec["env"]}}  # type: ignore[index, union-attr]
    process = subprocess.Popen(
        [spec["command"], *spec["args"]],  # type: ignore[list-item, misc]
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=env,
    )
    assert process.stdin is not None and process.stdout is not None

    def ask(message_id: int, method: str, params: dict[str, object]) -> dict[str, object]:
        message = {"jsonrpc": "2.0", "id": message_id, "method": method, "params": params}
        process.stdin.write(json.dumps(message).encode() + b"\n")  # type: ignore[union-attr]
        process.stdin.flush()  # type: ignore[union-attr]
        return json.loads(process.stdout.readline())  # type: ignore[union-attr]

    ask(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    tools = ask(2, "tools/list", {})["result"]["tools"]  # type: ignore[index]
    if visual:
        prefix = "mantle.learning.visual."

        def author(op: str, args: dict[str, object]) -> str:
            answer = ask(next(ids), "tools/call", {"name": prefix + op, "arguments": args})
            result = answer["result"]
            assert not result["isError"]
            return result["content"][0]["text"]

        try:
            response = author("ids", {"recipe": "pipeline", "data": {"items": ["提取", "排序"]}})
            spec = json.loads(response)["spec"]
            explanation = {
                "what": "排序流程",
                "steps": ["提取", "排序"],
                "legend": "流程图",
                "myths": ["误区一", "误区二"],
                "remember": "先提取",
                "quiz": {"q": "先做什么", "a": "提取"},
            }
            issues = json.loads(author("check", {"spec": spec, "explanation": explanation}))
            assert not any(i["level"] == "error" for i in issues)
            assert author("sheet", {"spec": spec}).startswith("<svg ")
            assert author("render", {"spec": spec, "step": 0}).startswith("<svg ")
            return author(
                "submit",
                {
                    "space_id": "00000000-0000-4000-8000-000000000001",
                    "key": "flow",
                    "kind": "flow",
                    "title": "排序流程",
                    "spec": spec,
                    "explanation": explanation,
                },
            )
        finally:
            process.stdin.close()
            process.wait(5)
    name = "memory.remember" if remember else "memory.recall"
    arguments = (
        {"kind": "fact", "content": "Validation uses split B."} if remember else {"query": "split"}
    )
    called = ask(3, "tools/call", {"name": name, "arguments": arguments})
    process.stdin.close()
    process.wait(5)
    result = called["result"]
    return (
        f"tools={','.join(t['name'] for t in tools)} "  # type: ignore[index, union-attr]
        f"{name.split('.')[1]}={result['content'][0]['text']} error={result['isError']}"  # type: ignore[index]
    )


def send(message: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def call(method: str, params: dict[str, object]) -> dict[str, object]:
    number = next(ids)
    send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
    while True:
        reply = json.loads(sys.stdin.readline())
        if reply.get("id") == number:
            return reply


def update(session: str, body: dict[str, object]) -> None:
    send(
        {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": session, "update": body},
        }
    )


for line in sys.stdin:
    message = json.loads(line)
    method, params = message.get("method"), message.get("params", {})
    if method == "initialize":
        send(
            {
                "jsonrpc": "2.0",
                "id": message["id"],
                "result": {
                    "protocolVersion": 2 if "--bad-version" in sys.argv else 1,
                    "agentCapabilities": {"loadSession": True},
                    "authMethods": [],
                },
            }
        )
    elif method == "session/load":
        if params["sessionId"] == "missing":
            send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -1, "message": "Gone"}})
            continue
        servers[:] = params.get("mcpServers") or []
        update(
            params["sessionId"],
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "OLD HISTORY "},
            },
        )
        send({"jsonrpc": "2.0", "id": message["id"], "result": None})
    elif method == "session/new":
        servers[:] = params.get("mcpServers") or []
        opened.update(meta=params.get("_meta"), cwd=params["cwd"], files=os.listdir(params["cwd"]))
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"sessionId": "s-1"}})
    elif method == "session/prompt":
        session = params["sessionId"]
        prompt = params["prompt"][0]["text"]
        if prompt == "hold":
            while json.loads(sys.stdin.readline()).get("method") != "session/cancel":
                pass
            Path("saved").write_text(session)
            send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "cancelled"}})
            continue
        if prompt == "env":
            seen = {k: v for k, v in os.environ.items() if k.startswith("MANTLE_")}
            update(
                session,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": json.dumps(seen, sort_keys=True)},
                },
            )
            send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
            continue
        if prompt.endswith("inspect-brief"):
            handoff = Path(".mantle/context.md")
            content = handoff.read_text(encoding="utf-8") if handoff.exists() else None
            inspection = json.dumps({"prompt": prompt, "file": content, "mcp": bool(servers)})
            update(
                session,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": inspection},
                },
            )
            send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
            continue
        if prompt.startswith("mcp|") or prompt.endswith("mcp|remember"):
            text = use_mantle_tools(
                remember=prompt.endswith("mcp|remember"), visual=prompt == "mcp|visual"
            )
            update(
                session,
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
            )
            send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
            continue
        if prompt.startswith("w|"):
            update(
                session,
                {
                    "sessionUpdate": "plan",
                    "entries": [
                        {"content": "Read notes", "priority": "high", "status": "completed"},
                        {"content": "Edit notes", "priority": "high", "status": "in_progress"},
                    ],
                },
            )
        update(
            session,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "t1",
                "title": "Edit notes.md",
                "kind": "edit",
                "status": "pending",
            },
        )
        permission = call(
            "session/request_permission",
            {
                "sessionId": session,
                "toolCall": {
                    "toolCallId": "t1",
                    "title": "Edit notes.md",
                    "kind": "edit",
                    "locations": [{"path": prompt.split("|")[1]}],
                    "rawInput": {"file_path": prompt.split("|")[1], "private": "must-stay-local"},
                },
                "options": [
                    {"optionId": "no", "name": "Reject", "kind": "reject_once"},
                    {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                ],
            },
        )
        chosen = permission["result"]["outcome"].get("optionId")
        target = prompt.split("|")[1]
        written = call(
            "fs/write_text_file", {"sessionId": session, "path": target, "content": "hi\n"}
        )
        read = call("fs/read_text_file", {"sessionId": session, "path": target})
        outside = call("fs/read_text_file", {"sessionId": session, "path": "/etc/hostname"})
        update(
            session,
            {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"},
        )
        if prompt.startswith("duty|"):
            text = json.dumps(
                {
                    "permission": chosen,
                    "read_denied": "error" in read,
                    "write_denied": "error" in written,
                    "mcp": bool(servers),
                    **(opened if prompt.endswith("|session") else {}),
                }
            )
            update(
                session,
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
            )
            send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
            continue
        text = (
            f"chose={chosen} read={read['result']['content'].strip()} outside={'error' in outside}"
        )
        update(
            session,
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
        )
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
