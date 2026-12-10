"""A minimal ACP agent for tests: it asks permission, writes and reads a file, then answers."""

import json
import sys
from itertools import count

ids = count(100)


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
                    "protocolVersion": 1,
                    "agentCapabilities": {"loadSession": True},
                    "authMethods": [],
                },
            }
        )
    elif method == "session/load":
        update(
            params["sessionId"],
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "OLD HISTORY "},
            },
        )
        send({"jsonrpc": "2.0", "id": message["id"], "result": None})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"sessionId": "s-1"}})
    elif method == "session/prompt":
        session = params["sessionId"]
        prompt = params["prompt"][0]["text"]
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
                "toolCall": {"toolCallId": "t1", "title": "Edit notes.md"},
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
        text = (
            f"chose={chosen} read={read['result']['content'].strip()} outside={'error' in outside}"
        )
        update(
            session,
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
        )
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"stopReason": "end_turn"}})
