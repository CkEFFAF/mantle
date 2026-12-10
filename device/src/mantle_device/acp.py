"""Drive a coding agent on this device through the Agent Client Protocol (ACP).

Mantle is the ACP client: it starts the agent's command, opens or resumes a session in an
allowed folder, sends one prompt and streams the agent's updates back to the gateway. The
agent may read and write text files only inside the allowed folders. Running the agent in a
folder is what the owner approved, so the agent's own permission requests inside that run
are answered with "allow once".

Configured agents live in ``agents.json``; ``mantle device agent add NAME -- COMMAND``
adds one. Common ACP adapters are known by name.
"""

import asyncio
import json
import os
import shutil
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any

from .errors import DeviceError
from .storage import _read, atomic_write

PROTOCOL_VERSION = 1
MAX_TEXT = 64 * 1024
MAX_LINE = 8 * 1024 * 1024
KNOWN_AGENTS: dict[str, list[str]] = {
    "claude": ["npx", "-y", "@zed-industries/claude-code-acp"],
    "codex": ["npx", "-y", "@zed-industries/codex-acp"],
    "gemini": ["gemini", "--experimental-acp"],
}

type Emit = Callable[[str, str], Awaitable[None]]
type Inside = Callable[[object], Path]


class AgentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _agents_file(directory: Path) -> Path:
    return directory / "agents.json"


def configured_agents(directory: Path) -> dict[str, list[str]]:
    try:
        raw = json.loads(_read(_agents_file(directory), 64 * 1024))
    except (DeviceError, OSError, ValueError):
        raw = {}
    found = dict(KNOWN_AGENTS)
    if isinstance(raw, dict):
        for name, command in raw.items():
            if isinstance(command, list) and command and all(isinstance(c, str) for c in command):
                found[str(name)] = command
    return found


def set_agent(directory: Path, name: str, command: list[str] | None) -> None:
    try:
        raw = json.loads(_read(_agents_file(directory), 64 * 1024))
    except (DeviceError, OSError, ValueError):
        raw = {}
    current = raw if isinstance(raw, dict) else {}
    if command is None:
        current.pop(name, None)
    else:
        current[name] = command
    atomic_write(_agents_file(directory), json.dumps(current, indent=2).encode("utf-8"))


def available_agents(directory: Path) -> list[str]:
    return sorted(
        name for name, command in configured_agents(directory).items() if shutil.which(command[0])
    )


@dataclass(slots=True)
class _Client:
    process: asyncio.subprocess.Process
    inside: Inside
    emit: Emit
    text: list[str] = field(default_factory=list)
    tool_calls: int = 0
    replaying: bool = False
    _ids: Any = field(default_factory=lambda: count(1))
    _waiting: dict[int, asyncio.Future[Any]] = field(default_factory=dict)
    _writing: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def _write(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        async with self._writing:
            self.process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            await self.process.stdin.drain()

    async def request(self, method: str, params: dict[str, Any]) -> Any:
        number = next(self._ids)
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._waiting[number] = future
        await self._write({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        return await future

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def read(self) -> None:
        """Dispatch the agent's messages until its output closes."""
        assert self.process.stdout is not None
        while line := await self.process.stdout.readline():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if "method" in message:
                if "id" in message:
                    asyncio.create_task(self._answer(message))
                else:
                    await self._update(message)
                continue
            future = self._waiting.pop(message.get("id"), None) if "id" in message else None
            if future is None or future.done():
                continue
            if "error" in message:
                error = message["error"] if isinstance(message["error"], dict) else {}
                future.set_exception(
                    AgentError("agent_error", str(error.get("message", "The agent failed"))[:500])
                )
            else:
                future.set_result(message.get("result"))
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(AgentError("agent_exited", "The agent exited"))

    async def _answer(self, message: dict[str, Any]) -> None:
        method, params = message.get("method"), message.get("params") or {}
        try:
            result = await self._serve(str(method), params)
            reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        except AgentError as error:
            reply = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32000, "message": str(error)},
            }
        except Exception as error:  # noqa: BLE001 - the agent learns only the type.
            reply = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32603, "message": type(error).__name__},
            }
        await self._write(reply)

    async def _serve(self, method: str, params: dict[str, Any]) -> Any:
        if method == "session/request_permission":
            options = params.get("options") or []
            chosen = next(
                (o for o in options if o.get("kind") == "allow_once"),
                next((o for o in options if str(o.get("kind", "")).startswith("allow")), None),
            )
            title = (params.get("toolCall") or {}).get("title") or "a tool"
            if chosen is None:
                await self.emit("warning", json.dumps({"acp": "permission", "denied": title}))
                return {"outcome": {"outcome": "cancelled"}}
            await self.emit("info", json.dumps({"acp": "permission", "allowed": str(title)[:300]}))
            return {"outcome": {"outcome": "selected", "optionId": chosen.get("optionId")}}
        if method == "fs/read_text_file":
            path = self.inside(params.get("path"))
            lines = path.read_text("utf-8", errors="replace").splitlines(keepends=True)
            start = max(int(params.get("line") or 1) - 1, 0)
            limit = params.get("limit")
            chosen_lines = lines[start : start + int(limit)] if limit else lines[start:]
            return {"content": "".join(chosen_lines)}
        if method == "fs/write_text_file":
            path = self.inside(params.get("path"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(params.get("content", "")), "utf-8")
            await self.emit("info", json.dumps({"acp": "wrote", "path": str(path)}))
            return None
        raise AgentError("not_found", f"Mantle does not offer {method}")

    async def _update(self, message: dict[str, Any]) -> None:
        if message.get("method") != "session/update" or self.replaying:
            return
        update = (message.get("params") or {}).get("update") or {}
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            content = update.get("content") or {}
            text = content.get("text") if isinstance(content, dict) else None
            if isinstance(text, str) and text:
                if kind == "agent_message_chunk":
                    self.text.append(text)
                event = "text" if kind == "agent_message_chunk" else "thought"
                for start in range(0, len(text), 3000):
                    await self.emit(
                        "info", json.dumps({"acp": event, "text": text[start : start + 3000]})
                    )
        elif kind == "tool_call":
            self.tool_calls += 1
            title = str(update.get("title") or "tool")[:300]
            await self.emit(
                "info", json.dumps({"acp": "tool", "title": title, "status": update.get("status")})
            )
        elif kind == "tool_call_update" and update.get("status") in ("completed", "failed"):
            await self.emit(
                "info",
                json.dumps(
                    {
                        "acp": "tool_done",
                        "id": update.get("toolCallId"),
                        "status": update.get("status"),
                    }
                ),
            )
        elif kind == "plan":
            entries = [str(e.get("content", ""))[:200] for e in update.get("entries") or []][:20]
            await self.emit("info", json.dumps({"acp": "plan", "entries": entries}))


async def run_agent(
    command: list[str],
    cwd: Path,
    prompt: str,
    inside: Inside,
    emit: Emit,
    *,
    session_id: str | None = None,
    timeout: float = 3600,
) -> dict[str, object]:
    """Run one prompt turn and return the stop reason, the reply text and the session id."""
    if shutil.which(command[0]) is None:
        raise AgentError("not_found", f"{command[0]} is not installed on this device")
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=MAX_LINE,
        env=dict(os.environ),
        start_new_session=sys.platform != "win32",
    )
    client = _Client(process, inside, emit)
    reader = asyncio.create_task(client.read())
    session = session_id
    try:
        async with asyncio.timeout(timeout):
            started = await client.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": {
                        "fs": {"readTextFile": True, "writeTextFile": True},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "mantle", "title": "Mantle", "version": "0.1.0"},
                },
            )
            can_load = bool(((started or {}).get("agentCapabilities") or {}).get("loadSession"))
            if session and can_load:
                client.replaying = True
                try:
                    await client.request(
                        "session/load", {"sessionId": session, "cwd": str(cwd), "mcpServers": []}
                    )
                except AgentError:
                    session = None
                client.replaying = False
            else:
                session = None
            if session is None:
                opened = await client.request("session/new", {"cwd": str(cwd), "mcpServers": []})
                session = str((opened or {}).get("sessionId"))
            try:
                finished = await client.request(
                    "session/prompt",
                    {"sessionId": session, "prompt": [{"type": "text", "text": prompt}]},
                )
            except asyncio.CancelledError:
                await client.notify("session/cancel", {"sessionId": session})
                raise
    except TimeoutError:
        raise AgentError("timeout", "The agent did not finish in time") from None
    finally:
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()
        reader.cancel()
    reply = "".join(client.text)
    return {
        "stop_reason": (finished or {}).get("stopReason", "end_turn"),
        "text": reply[-MAX_TEXT:],
        "session_id": session,
        "tool_calls": client.tool_calls,
    }
