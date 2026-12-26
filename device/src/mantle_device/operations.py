"""Operations the gateway may invoke on this device, inside the folders the owner allowed.

The owner allows folders with ``mantle device allow PATH``. Every path an operation touches,
including a command's working directory, must resolve (after following links) inside one of
them. With no allowed folder, file and command operations are refused.
MCP servers use a separate local registration with fixed argv. The gateway
cannot supply an executable, arguments to the process or its environment.
"""

import asyncio
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from . import admin, direct, files, guest, jobs, proxy, proxy_socket, relay, remote, sdk, status
from .acp import AgentError, agent_settings, available_agents, run_agent
from .agent_models import read_models
from .agents import catalog, patch, sandbox
from .background import Background
from .brief import BriefUnavailable
from .connector_stdio import StdioServers
from .errors import OperationError as OperationError
from .features import FEATURES as FEATURES
from .features import advertised_features
from .files import allowed_roots
from .local_model import LocalModel
from .quiet import NO_WINDOW
from .quota import read_quota, where_it_starts

# Keep the pre-files.v2 configuration helper available to existing integrations.
set_allowed = files.set_allowed

MAX_LINE = 4000
_SCOPE = re.compile(
    r"user:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/domain:research/"
    r"project:[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?"
)


def research_env(raw: object) -> dict[str, str] | None:
    """Identifiers of the research project chat a local agent works in (m32 §4.18), as env vars.

    Anything malformed is ignored: the agent then simply runs without the research context.
    """
    if not isinstance(raw, dict):
        return None
    scope = raw.get("scope")
    if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
        return None
    env = {"MANTLE_SCOPE": scope}
    for key, name in (
        ("conversation_id", "MANTLE_CONVERSATION_ID"),
        ("bot_id", "MANTLE_BOT_ID"),
        ("task_id", "MANTLE_TASK_ID"),
    ):
        value = raw.get(key)
        try:
            env[name] = str(UUID(str(value)))
        except ValueError:
            return None
    return env


def _with_client(path: str) -> str:
    """Bots are told to use ``mantle``, also where the shell of the service would not find it."""
    name, own = "mantle.exe" if os.name == "nt" else "mantle", Path(sys.executable).parent
    if any(os.path.isfile(os.path.join(p, name)) for p in path.split(os.pathsep) if p):
        return path
    return os.pathsep.join(p for p in (path, str(own)) if p) if (own / name).is_file() else path


TAIL = 16 * 1024
MAX_TIMEOUT = 24 * 3600
type Emit = Callable[[str, str], Awaitable[None]]
type ToolCall = Callable[[str, dict[str, Any]], Awaitable[tuple[bool, str]]]
"""Send a log line: ``(level, message)``."""


def _choice(value: object) -> str | None:
    """A model or thinking level the bot's owner chose; nothing means the agent's own default."""
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r"[^\s\x00-\x1f]{1,120}", value):
        return value
    raise OperationError("validation_failed", "Invalid model choice")


@dataclass(slots=True)
class Operations:
    directory: Path
    """The client's configuration directory, where ``allowed.json`` lives."""

    local_model: LocalModel | None = field(default_factory=LocalModel.from_environment)
    _files: files.DeviceFiles = field(init=False)
    _stdio: StdioServers = field(default_factory=StdioServers, init=False)
    _guests: guest.GuestJobs = field(default_factory=guest.GuestJobs, init=False)
    _direct: direct.DirectCopies = field(init=False)
    _quota: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)
    relays: relay.Relays = field(init=False)
    sockets: proxy_socket.Sockets = field(init=False)
    _proxy: proxy.LocalProxy = field(init=False)
    remotes: remote.Remotes = field(init=False)
    background: Background = field(init=False)

    def __post_init__(self) -> None:
        self._files = files.DeviceFiles(self.directory)
        self._direct = direct.DirectCopies(self._files)
        self.relays = relay.Relays(self.directory)
        self.sockets = proxy_socket.Sockets(self.directory)
        self._proxy = proxy.LocalProxy(self.directory)
        self.remotes = remote.Remotes(self.directory)
        self.background = Background(self.directory)

    def features(self) -> tuple[str, ...]:
        return advertised_features(self.local_model)

    def close_transfers(self, *, reconnect: bool = False) -> None:
        self._stdio.close()
        self._direct.close()
        self._files.close(reconnect=reconnect)
        if not reconnect:  # A session outlives a short break of the connection.
            self.remotes.close()

    def _inside(self, raw: object, *, must_exist: bool = True, granted_root: object = None) -> Path:
        if not isinstance(raw, str) or not raw or "\x00" in raw:
            raise OperationError("validation_failed", "A path is required")
        roots = allowed_roots(self.directory)
        if not roots:
            raise OperationError(
                "forbidden", "No folder is allowed on this device (mantle device allow PATH)"
            )
        path = Path(raw).expanduser()
        target = path.resolve(strict=must_exist)
        if not any(target == root or target.is_relative_to(root) for root in roots):
            raise OperationError("forbidden", "The path is outside the allowed folders")
        if granted_root is not None:
            if not isinstance(granted_root, str) or not granted_root:
                raise OperationError("validation_failed", "Invalid granted folder")
            boundary = Path(os.path.abspath(Path(granted_root).expanduser()))
            if not target.is_relative_to(boundary):
                raise OperationError("forbidden", "The path is outside the granted folder")
        return target

    def _starts(self, usual: object) -> list[Path]:
        """Allowed folders an agent may be asked from, the one it usually works in first."""
        found = [root for root in allowed_roots(self.directory) if root.is_dir()][:2]
        with suppress(OperationError, OSError):
            folder = self._inside(usual)
            if folder.is_dir():
                found = [folder, *(root for root in found if root != folder)]
        return found

    async def run(
        self, op: str, args: dict[str, Any], emit: Emit, call: ToolCall | None = None
    ) -> object:
        if op.startswith("connector."):
            return await self._stdio.run(op, args)
        if op == "agent.patch":
            return await asyncio.to_thread(patch.read, self.directory, args)
        if op == "agent.catalog":
            return await asyncio.to_thread(catalog.detect, self.directory)
        if op == "agent.run":
            try:
                return await self.agent(args, emit, call)
            except FileNotFoundError:
                raise OperationError("not_found", "No such file or folder") from None
            except PermissionError:
                raise OperationError(
                    "forbidden", "The device user cannot access that path"
                ) from None
        if op in (
            "files.list",
            "files.stat",
            "files.read",
            "files.search",
            "files.write",
            "files.delete",
            "files.mkdir",
        ):
            return await asyncio.to_thread(self._files.run, op, args)
        if op == "system.status":
            return await asyncio.to_thread(status.read_status)
        if op in ("agent.quota", "agent.models"):
            settings = agent_settings(self.directory).get(str(args.get("agent", "")))
            if settings is None:
                raise OperationError("not_found", "No such agent on this device")
            async with self._quota:  # One agent process at a time is enough for a meter.
                read = read_models if op == "agent.models" else read_quota
                folders = self._starts(args.get("cwd"))
                try:
                    return await where_it_starts(
                        folders, lambda folder: read(settings[0], folder=folder)
                    )
                except AgentError as error:
                    raise OperationError(error.code, str(error)) from None
        if op.startswith("transfer."):
            return await self._direct.run(op, args, emit)
        if op.startswith("guest."):
            return await self._guests.run(op, args)
        if op.startswith("background."):
            return await self.background.run(op, args)
        if op.startswith("relay."):
            return await self.relays.run(op, args)
        if op.startswith("remote."):
            return await self.remotes.run(op, args)
        if op.startswith("proxy.ws."):
            return await self.sockets.run(op, args)
        if op in ("proxy.http", "proxy.read"):
            return await asyncio.to_thread(self._proxy.run, op, args)
        if op.startswith("model."):
            from mantle_protocol.model_completion import MODEL_COMPLETE

            handler = self.complete_model if op == MODEL_COMPLETE else None
        else:
            handler = {
                "system.info": self.info,
                "shell.exec": self.execute,
                "compute.job": self.compute,
            }.get(op)
        if handler is None:
            raise OperationError("not_found", f"This device does not offer {op}")
        try:
            return await handler(args, emit)
        except FileNotFoundError:
            raise OperationError("not_found", "No such file or folder") from None
        except PermissionError:
            raise OperationError("forbidden", "The device user cannot access that path") from None

    async def complete_model(self, args: dict[str, Any], emit: Emit) -> object:
        if self.local_model is None:
            raise OperationError("not_found", "This device has no local model configured")
        from mantle_protocol.model_completion import LocalCompletionRequest, model_id_feature
        from pydantic import ValidationError

        try:
            request = LocalCompletionRequest.model_validate(args)
        except ValidationError:
            raise OperationError("validation_failed", "Invalid local model request") from None
        if request.model_id != model_id_feature(self.local_model.model):
            raise OperationError("provider_unavailable", "The configured device model changed")

        import httpx

        try:
            response = await self.local_model.complete(request)
        except (httpx.HTTPError, ValueError):
            raise OperationError(
                "provider_unavailable", "The device model is unavailable"
            ) from None
        return response.model_dump(mode="json")

    async def info(self, args: dict[str, Any], emit: Emit) -> object:
        return {
            "hostname": socket.gethostname(),
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "cpus": os.cpu_count(),
            "allowed": [str(root) for root in allowed_roots(self.directory)],
            "home": os.path.realpath(Path.home()),
            "file_service": "files.v2",
            "agents": available_agents(self.directory),
            "admin": await asyncio.to_thread(admin.held, fresh=True),
        }

    async def agent(self, args: dict[str, Any], emit: Emit, call: ToolCall | None = None) -> object:
        from .agents import runner
        from .agents.workspace import Workspace
        from .mcp import PERMISSION_TOOL, ToolRelay

        granted_root = args.get("allowed_root")
        cwd = self._inside(args.get("cwd"), granted_root=granted_root)
        if not cwd.is_dir():
            raise OperationError("validation_failed", "The working folder does not exist")
        name = str(args.get("agent", ""))
        settings = agent_settings(self.directory).get(name)
        if settings is None:
            raise OperationError("not_found", f"No agent named {name} on this device")
        command, mcp = settings
        profile = catalog.profile(self.directory, name)
        if args.get("expected_tier", profile.tier) != profile.tier:
            raise OperationError("state_conflict", "Refresh the local agent inventory")
        duty = args.get("duty") is True
        if duty:
            if (
                not granted_root
                or not mcp
                or call is None
                or profile.tier != "acp"
                or profile.delivery != "none"
            ):
                raise OperationError("state_conflict", "Agent is unavailable for duty tasks")
            if set(args) - {
                "agent",
                "cwd",
                "prompt",
                "allowed_root",
                "duty",
                "expected_tier",
                "timeout_s",
                "web",
                "model",
                "effort",
            }:
                raise OperationError("forbidden", "A duty must use a fresh session")

            async def discard(_level: str, _message: str) -> None:
                # Only structured draft output is returned to Mantle for validation.
                return None

            emit = discard
        brief = args.get("brief", "")
        fallback_brief = args.get("fallback_brief")
        if "brief" in args or "fallback_brief" in args:
            if call is None or not granted_root:
                raise OperationError("forbidden", "No approved session for this brief")
            if (
                any(
                    not isinstance(part, str) or len(part.encode()) > 32_768
                    for part in (brief, fallback_brief)
                    if part is not None
                )
                or brief is None
            ):
                raise OperationError("validation_failed", "Invalid session brief")
        prompt = args.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise OperationError("validation_failed", "A prompt is required")
        extra_env = None if duty else research_env(args.get("research"))
        session = args.get("session_id")
        fallback = args.get("fallback_prompt")
        ask = None
        if call is not None and granted_root and not duty:

            async def ask(request: str) -> str:
                ok, content = await call(PERMISSION_TOOL, {"request": request})
                if not ok:
                    return "unavailable"
                try:
                    status = json.loads(content).get("status")
                except (ValueError, AttributeError):
                    return "unavailable"
                return status if isinstance(status, str) else "unavailable"

        if profile.tier != "acp":
            sandbox.require(command, profile.tier, args)
        workspace = None
        if profile.delivery != "none":
            if not granted_root:
                raise OperationError("forbidden", "An authorized task is required")
            workspace = await Workspace.prepare(
                self.directory, cwd, args.get("session_key"), profile.delivery
            )
            cwd = workspace.root
            session = None
        timeout = min(float(args.get("timeout_s", 3600)), MAX_TIMEOUT)
        if profile.tier != "acp":
            assert workspace
            full_prompt = fallback if isinstance(fallback, str) else prompt
            full_brief = fallback_brief if isinstance(fallback_brief, str) else brief
            async with sandbox.isolated(command, cwd) as invocation:
                result = await runner.run(
                    invocation,
                    cwd,
                    full_brief + "\n" + full_prompt,
                    emit,
                    timeout,
                    terminal=profile.tier == "terminal",
                    stop=_stop,
                )
            result["delivery"] = await workspace.finish()
            return result
        web = duty and args.get("web") is True
        try:
            async with AsyncExitStack() as stack:
                if web:
                    # What the agent reads on the web must not reach the owner's files (0020 §3).
                    empty = TemporaryDirectory(prefix="mantle-web-", ignore_cleanup_errors=True)
                    cwd = Path(stack.enter_context(empty))
                servers: list[dict[str, object]] = []
                if mcp and call is not None:
                    relay = await stack.enter_async_context(ToolRelay(call))
                    servers.append(relay.server_spec())
                reply = await run_agent(
                    command,
                    cwd,
                    prompt,
                    workspace.inside
                    if workspace
                    else lambda raw: self._inside(raw, must_exist=False, granted_root=granted_root),
                    emit,
                    session_id=session if isinstance(session, str) else None,
                    extra_env=extra_env,
                    sdk_env=None if duty else sdk.environment(self.directory),
                    fallback_prompt=fallback if isinstance(fallback, str) else None,
                    timeout=min(float(args.get("timeout_s", 3600)), MAX_TIMEOUT),
                    mcp_servers=servers,
                    brief=brief,
                    fallback_brief=fallback_brief,
                    via_file=not mcp,
                    ask=None if duty else ask,
                    duty=duty,
                    web=web,
                    model=_choice(args.get("model")),
                    effort=_choice(args.get("effort")),
                    # A patch run works in a throwaway copy and delivers its own diff.
                    track=workspace is None,
                    admin=args.get("admin") is True and not duty,
                )
                if duty:
                    return {"text": reply.get("text"), "stop_reason": reply.get("stop_reason")}
                if workspace:
                    reply["delivery"] = await workspace.finish()
                    reply.pop("session_id", None)
                return reply
        except BriefUnavailable:
            raise OperationError("forbidden", "The agent context file is unavailable") from None
        except AgentError as error:
            raise OperationError(
                "device_unavailable"
                if error.code == "agent_exited"
                else "not_found"
                if error.code == "not_found"
                else "service_unavailable",
                str(error),
            ) from None

    async def compute(self, args: dict[str, Any], emit: Emit) -> object:
        if not isinstance(args.get("allowed_root"), str):
            raise OperationError("forbidden", "Compute jobs need a granted folder")
        cwd = self._inside(args.get("cwd"), granted_root=args["allowed_root"])
        step = jobs.command(args, cwd)
        try:
            result = await self.execute(
                {
                    "cwd": str(cwd),
                    "argv": step.argv,
                    "timeout_s": args.get("timeout_s", 600),
                    "allowed_root": args["allowed_root"],
                },
                emit,
            )
        except BaseException:
            await step.cleanup()
            raise
        if isinstance(result, dict) and result.get("timed_out"):
            await step.cleanup()
        return result

    async def execute(self, args: dict[str, Any], emit: Emit) -> object:
        cwd = self._inside(args.get("cwd"), granted_root=args.get("allowed_root"))
        if not cwd.is_dir():
            raise OperationError("validation_failed", "The working folder does not exist")
        timeout = min(float(args.get("timeout_s", 600)), MAX_TIMEOUT)
        argv = args.get("argv")
        command = args.get("command")
        env = {**os.environ, **{str(k): str(v) for k, v in (args.get("env") or {}).items()}}
        env["PATH"] = _with_client(env.get("PATH") or "")
        root = args.get("admin") is True
        rights = await asyncio.to_thread(admin.held, fresh=root)
        if root and rights not in ("root", "sudo"):
            raise OperationError(
                "forbidden", "This device's account cannot become administrator without a password"
            )
        if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
            argv = None
            if (root or rights == "sudo") and isinstance(command, str) and command.strip():
                argv = ["/bin/sh", "-c", command]
        if argv and root:
            argv = admin.as_root(argv)
        elif argv:
            argv = admin.without(argv)
        elif not (isinstance(command, str) and command.strip()):
            raise OperationError("validation_failed", "Give argv (a list) or a command")
        if args.get("background") is True:
            key, told = args.get("job_id"), args.get("experiment")
            if told is not None:
                env.update(self.background.experiment(key, told))
            context = told.get("context", {}) if isinstance(told, dict) else None
            return await self.background.start(
                key, argv or str(command), cwd, env, context, sdk.package()
            )
        patience = args.get("patience_s")
        if isinstance(patience, (int, float)) and 0 < patience < timeout and not root:
            held = await self.background.hold(
                args.get("job_id"), argv or str(command), cwd, env, emit, float(patience), timeout
            )
            if held is not None:
                return held
        if argv:
            process = await asyncio.create_subprocess_exec(
                *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=sys.platform != "win32", creationflags=NO_WINDOW,
            )  # fmt: skip
        else:
            process = await asyncio.create_subprocess_shell(
                str(command), cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=sys.platform != "win32", creationflags=NO_WINDOW,
            )  # fmt: skip
        return await stream_process(process, emit, timeout)


async def stream_process(
    process: asyncio.subprocess.Process, emit: Emit, timeout: float
) -> dict[str, object]:
    """Forward output lines as logs; keep the tails; stop the process on timeout or cancel."""
    tails = {"stdout": bytearray(), "stderr": bytearray()}
    started = time.monotonic()

    async def pump(name: str, stream: asyncio.StreamReader | None) -> None:
        if stream is None:
            return
        # readline() fails on unbroken lines longer than the reader limit. Keep
        # only a bounded prefix for the wire and a rolling tail for the result.
        prefix = bytearray()
        tail = tails[name]
        while chunk := await stream.read(16384):
            tail.extend(chunk)
            del tail[:-TAIL]
            for part in chunk.splitlines(keepends=True):
                prefix.extend(part[: 4 * MAX_LINE - len(prefix)])
                if part.endswith((b"\n", b"\r")):
                    text = prefix.decode("utf-8", "replace").rstrip("\r\n")[:MAX_LINE]
                    if text:
                        await emit("error" if name == "stderr" else "info", text)
                    prefix.clear()
        if prefix:
            await emit(
                "error" if name == "stderr" else "info",
                prefix.decode("utf-8", "replace")[:MAX_LINE],
            )

    timed_out = False
    readers = [
        asyncio.create_task(pump("stdout", process.stdout)),
        asyncio.create_task(pump("stderr", process.stderr)),
    ]
    complete = False
    try:
        async with asyncio.timeout(timeout):
            await asyncio.gather(*readers)
            await process.wait()
            complete = True
    except TimeoutError:
        timed_out = True
    finally:
        if not complete:
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
            await _stop(process)
            # A full pipe can otherwise keep wait() blocked even after kill.
            await asyncio.wait_for(process.communicate(), 5)
    return {
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "duration_s": round(time.monotonic() - started, 3),
        "stdout_tail": tails["stdout"].decode("utf-8", "replace"),
        "stderr_tail": tails["stderr"].decode("utf-8", "replace"),
    }


async def _stop(process: asyncio.subprocess.Process) -> None:
    if sys.platform == "win32" and process.returncode is None:
        try:
            killer = await asyncio.create_subprocess_exec(
                str(
                    Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                ),
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                creationflags=NO_WINDOW,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(killer.wait(), 5)
            except TimeoutError:
                killer.kill()
                await killer.wait()
        except OSError:
            pass
    try:
        if sys.platform != "win32":
            os.killpg(process.pid, 9)
        elif process.returncode is None:
            process.kill()
    except ProcessLookupError:
        pass
    except PermissionError:
        pass
    with suppress(OSError, subprocess.SubprocessError):
        await asyncio.to_thread(admin.stop_rest, process.pid)
