"""Drive a coding agent on this device through the Agent Client Protocol (ACP).

Mantle is the ACP client: it starts the agent's command, opens or resumes a session in an
allowed folder, sends one prompt and streams the agent's updates back to the gateway. The
agent may use Mantle's filesystem methods only inside the allowed folders. Permission
requests for additional agent actions are declined until Mantle can ask the device owner.

Configured agents live in ``agents.json``; ``mantle device agent add NAME -- COMMAND``
adds one. Common ACP adapters are known by name.
"""

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any

from .admin import stop_rest, without
from .brief import brief_prompt
from .changes import ChangeLog, read_text
from .errors import DeviceError
from .quiet import NO_WINDOW
from .storage import _read, atomic_write

PROTOCOL_VERSION = 1
MAX_TEXT = 64 * 1024
MAX_LINE = 8 * 1024 * 1024
KNOWN_AGENTS: dict[str, list[str]] = {
    "claude": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
    "codex": ["npx", "-y", "@agentclientprotocol/codex-acp"],
    "gemini": ["gemini", "--experimental-acp"],
}

PERMISSION_WAIT_S = 900.0
CANCEL_WAIT_S = 5.0
UNKNOWN_LIMIT = 15
"""Polls without an approval on the server before the device declines on its own."""

WEB_SESSION: dict[str, Any] = {
    "claudeCode": {
        "options": {
            "tools": ["WebSearch", "WebFetch"],
            "allowedTools": ["WebSearch", "WebFetch", "mcp__mantle"],
        }
    }
}
"""A duty that may use the web (0020 §3): Claude Code gets its web tools and this task's Mantle
tools, and has none for files or commands. Other agents ignore this and use their own search."""

type Emit = Callable[[str, str], Awaitable[None]]
type Inside = Callable[[object], Path]
type Ask = Callable[[str], Awaitable[str]]
"""Ask the gateway how the owner answered a permission request; returns its status."""


class AgentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _agents_file(directory: Path) -> Path:
    return directory / "agents.json"


def agent_settings(directory: Path) -> dict[str, tuple[list[str], bool]]:
    try:
        raw = json.loads(_read(_agents_file(directory), 64 * 1024))
    except (DeviceError, OSError, ValueError):
        raw = {}
    found = {name: (command, True) for name, command in KNOWN_AGENTS.items()}
    if isinstance(raw, dict):
        for name, settings in raw.items():
            mcp = True
            command = settings
            if isinstance(settings, dict) and settings.get("mcp") is False:
                command = settings.get("command")
                mcp = False
            if isinstance(command, list) and command and all(isinstance(c, str) for c in command):
                found[str(name)] = (command, mcp)
    return found


def configured_agents(directory: Path) -> dict[str, list[str]]:
    return {name: command for name, (command, _) in agent_settings(directory).items()}


def set_agent(directory: Path, name: str, command: list[str] | None, *, mcp: bool = True) -> None:
    try:
        raw = json.loads(_read(_agents_file(directory), 64 * 1024))
    except (DeviceError, OSError, ValueError):
        raw = {}
    current = raw if isinstance(raw, dict) else {}
    if command is None:
        current.pop(name, None)
    else:
        current[name] = command if mcp else {"command": command, "mcp": False}
    atomic_write(_agents_file(directory), json.dumps(current, indent=2).encode("utf-8"))


def available_agents(directory: Path) -> list[str]:
    return sorted(
        name for name, command in configured_agents(directory).items() if agent_command(command)
    )


def agent_command(command: list[str]) -> list[str] | None:
    if sys.platform != "win32" or command[0] != "npx":
        return command if shutil.which(command[0]) is not None else None

    # Start npm's Node entry point directly. Windows cannot spawn the bare npx batch shim.
    folders = [path for entry in os.get_exec_path() if (path := Path(entry)).is_absolute()]
    for folder in folders:
        native = folder / "npx.exe"
        if native.is_file():
            return [str(native), *command[1:]]
        entry_point = folder / "node_modules" / "npm" / "bin" / "npx-cli.js"
        if not (folder / "npx.cmd").is_file() or not entry_point.is_file():
            continue
        for node_folder in (folder, *folders):
            node = node_folder / "node.exe"
            if node.is_file():
                return [str(node), str(entry_point), *command[1:]]
    return None


@dataclass(slots=True)
class _Client:
    process: asyncio.subprocess.Process
    inside: Inside
    emit: Emit
    text: list[str] = field(default_factory=list)
    tool_calls: int = 0
    replaying: bool = False
    ask: Ask | None = None
    permission_wait: float = PERMISSION_WAIT_S
    duty: bool = False
    changes: ChangeLog | None = None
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
            return await self._permission(params)
        if self.duty:
            raise AgentError("forbidden", "Duty tasks may only call their assigned tools")
        if method == "fs/read_text_file":
            path = self.inside(params.get("path"))
            lines = path.read_text("utf-8", errors="replace").splitlines(keepends=True)
            start = max(int(params.get("line") or 1) - 1, 0)
            limit = params.get("limit")
            chosen_lines = lines[start : start + int(limit)] if limit else lines[start:]
            return {"content": "".join(chosen_lines)}
        if method == "fs/write_text_file":
            path = self.inside(params.get("path"))
            if self.changes is not None:
                self.changes.wrote(path, await asyncio.to_thread(read_text, path))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(params.get("content", "")), "utf-8")
            await self.emit("info", json.dumps({"acp": "wrote", "path": str(path)}))
            return None
        raise AgentError("not_found", f"Mantle does not offer {method}")

    async def _permission(self, params: dict[str, Any]) -> dict[str, Any]:
        options = [o for o in params.get("options") or [] if isinstance(o, dict)]
        call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        title = str(call.get("title") or "a tool")[:300]
        approved = False
        if self.ask is not None and any(o.get("kind") == "allow_once" for o in options):
            approved = await self._ask_owner(call, title)
        else:
            await self.emit("warning", json.dumps({"acp": "permission", "denied": title}))
        wanted = "allow_once" if approved else "reject_once"
        chosen = next((o for o in options if o.get("kind") == wanted), None)
        if chosen is None:
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": chosen.get("optionId")}}

    async def _ask_owner(self, call: dict[str, Any], title: str) -> bool:
        """Report the request and wait for the owner. Only an approval allows it."""
        assert self.ask is not None
        request = secrets.token_hex(12)
        paths = [
            str(location.get("path"))[:500]
            for location in call.get("locations") or []
            if isinstance(location, dict) and location.get("path")
        ][:5]
        # Never log rawInput (commands and credentials). Show only the declared
        # locations. Size the JSON itself before sending to the 4096-char log.
        detail = ", ".join(paths)[:500]
        report = {
            "acp": "permission",
            "request": request,
            "title": title,
            "kind": str(call.get("kind") or "")[:40],
            "paths": paths,
            "detail": detail,
        }
        while len(json.dumps(report, ensure_ascii=False)) > 4096:
            if report["detail"]:
                report["detail"] = ""
            elif paths:
                paths.pop()
            else:
                return False
        await self.emit("info", json.dumps(report, ensure_ascii=False))
        status, unknown = "unknown", 0
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.permission_wait
        while loop.time() < deadline:
            try:
                status = await asyncio.wait_for(self.ask(request), deadline - loop.time())
            except TimeoutError:
                status = "expired"
            except Exception:  # noqa: BLE001 - an unreachable gateway means no.
                status = "unavailable"
            if status == "unknown":
                unknown += 1
                if unknown >= UNKNOWN_LIMIT:
                    break
                await asyncio.sleep(min(2.0, max(0.0, deadline - loop.time())))
                continue
            if status != "pending":
                break
        approved = status == "approved"
        outcome = {"acp": "permission_done", "request": request, "approved": approved}
        await self.emit("info", json.dumps(outcome))
        return approved

    async def _update(self, message: dict[str, Any]) -> None:
        if message.get("method") != "session/update" or self.replaying:
            return
        update = (message.get("params") or {}).get("update") or {}
        kind = update.get("sessionUpdate")
        if self.changes is not None and kind in ("tool_call", "tool_call_update"):
            for item in await asyncio.to_thread(self.changes.update, update):
                await self.emit("info", json.dumps({"acp": "file", **item}, ensure_ascii=False))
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
            listed = [e for e in update.get("entries") or [] if isinstance(e, dict)][:20]
            entries = [str(e.get("content", ""))[:200] for e in listed]
            states = [str(e.get("status", ""))[:20] for e in listed]
            await self.emit(
                "info", json.dumps({"acp": "plan", "entries": entries, "states": states})
            )


_RESEARCH_CONTEXT = frozenset(
    {"MANTLE_SCOPE", "MANTLE_BOT_ID", "MANTLE_CONVERSATION_ID", "MANTLE_TASK_ID"}
)


def _agent_environment(
    duty: bool, research: dict[str, str] | None, sdk: dict[str, str] | None = None
) -> dict[str, str]:
    """Keep SDK configuration device-local and never inherit another task's context."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("MANTLE_")}
    if not duty:
        env.update(sdk or {})
        for key in ("MANTLE_URL", "MANTLE_TOKEN"):
            if key in os.environ:
                env[key] = os.environ[key]
        if research and _RESEARCH_CONTEXT <= research.keys():
            env.update({key: research[key] for key in _RESEARCH_CONTEXT})
    return env


async def stop_agent(process: asyncio.subprocess.Process, reader: asyncio.Task[None]) -> None:
    """End the agent with everything it started, then its reader."""
    try:
        if sys.platform != "win32":
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, 9)
            with suppress(OSError, subprocess.SubprocessError):
                await asyncio.to_thread(stop_rest, process.pid)
        elif process.returncode is None:
            import psutil

            with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                for child in reversed(psutil.Process(process.pid).children(recursive=True)):
                    with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                        child.kill()
            with suppress(ProcessLookupError):
                process.kill()
        with suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), 5)
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)


async def run_agent(
    command: list[str],
    cwd: Path,
    prompt: str,
    inside: Inside,
    emit: Emit,
    *,
    session_id: str | None = None,
    fallback_prompt: str | None = None,
    brief: str = "",
    fallback_brief: str | None = None,
    via_file: bool = False,
    timeout: float = 3600,
    mcp_servers: list[dict[str, object]] | None = None,
    ask: Ask | None = None,
    permission_wait: float = PERMISSION_WAIT_S,
    duty: bool = False,
    extra_env: dict[str, str] | None = None,
    sdk_env: dict[str, str] | None = None,
    web: bool = False,
    track: bool = True,
    model: str | None = None,
    effort: str | None = None,
    admin: bool = False,
) -> dict[str, object]:
    """Run one prompt turn and return the stop reason, the reply text and the session id."""
    from .agent_models import choose

    resolved = agent_command(command)
    if resolved is None:
        raise AgentError("not_found", f"{command[0]} is not installed on this device")
    if not admin:
        resolved = await asyncio.to_thread(without, resolved)
    process = await asyncio.create_subprocess_exec(
        *resolved,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=MAX_LINE,
        env=_agent_environment(duty, extra_env, sdk_env),
        start_new_session=sys.platform != "win32",
        creationflags=NO_WINDOW,
    )
    servers = list(mcp_servers or [])
    client = _Client(
        process,
        inside,
        emit,
        ask=None if duty else ask,
        permission_wait=permission_wait,
        duty=duty,
        changes=ChangeLog(cwd, inside) if track and not duty else None,
    )
    reader = asyncio.create_task(client.read())
    session, opened = session_id, None
    handoff = ExitStack()
    try:
        async with asyncio.timeout(timeout):
            started = await client.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": {
                        "fs": {"readTextFile": not duty, "writeTextFile": not duty},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "mantle", "title": "Mantle", "version": "0.1.0"},
                },
            )
            if (
                not isinstance(started, dict)
                or type(started.get("protocolVersion")) is not int
                or started["protocolVersion"] != PROTOCOL_VERSION
            ):
                raise AgentError("agent_error", "The agent does not support this ACP version")
            can_load = bool((started.get("agentCapabilities") or {}).get("loadSession"))
            if session and can_load:
                client.replaying = True
                try:
                    opened = await client.request(
                        "session/load",
                        {"sessionId": session, "cwd": str(cwd), "mcpServers": servers},
                    )
                except AgentError:
                    session = None
                client.replaying = False
            else:
                session = None
            resumed = session is not None
            if session is None:
                opened = await client.request(
                    "session/new",
                    {
                        "cwd": str(cwd),
                        "mcpServers": servers,
                        **({"_meta": WEB_SESSION} if duty and web else {}),
                    },
                )
                session = (opened or {}).get("sessionId")
                if not isinstance(session, str) or not session:
                    raise AgentError("agent_error", "The agent did not return a session id")
                if fallback_prompt is not None:
                    prompt = fallback_prompt
                if fallback_brief is not None:
                    brief = fallback_brief
            await choose(client, session, opened, model, effort)
            # Known before the turn ends, so a turn cut short can go on in the same session.
            await emit("info", json.dumps({"acp": "session", "id": session}))
            turn: asyncio.Task[Any] | None = None
            try:
                content = handoff.enter_context(
                    brief_prompt(cwd, inside, prompt, brief, via_file=via_file)
                )
                turn = asyncio.create_task(
                    client.request(
                        "session/prompt",
                        {"sessionId": session, "prompt": [{"type": "text", "text": content}]},
                    )
                )
                finished = await asyncio.shield(turn)
            except asyncio.CancelledError:
                with suppress(TimeoutError, OSError, AgentError):
                    await asyncio.wait_for(
                        client.notify("session/cancel", {"sessionId": session}), 1
                    )
                if turn is not None:
                    # The agent answers a cancelled turn once it has written its session down.
                    await asyncio.wait({turn}, timeout=CANCEL_WAIT_S)
                    turn.cancel()
                    await asyncio.gather(turn, return_exceptions=True)
                raise
    except TimeoutError:
        raise AgentError("timeout", "The agent did not finish in time") from None
    finally:
        try:
            await stop_agent(process, reader)
        finally:
            # On Windows a live agent may still hold a read handle.
            handoff.close()
    from .agents.runner import usage

    reply = "".join(client.text)
    changed = await asyncio.to_thread(client.changes.report) if client.changes else []
    return {
        **({"files": changed} if changed else {}),
        "stop_reason": (finished or {}).get("stopReason", "end_turn"),
        "text": reply[-MAX_TEXT:],
        "session_id": session,
        "resumed": resumed,
        "tool_calls": client.tool_calls,
        "usage": usage((finished or {}).get("usage")),
    }
