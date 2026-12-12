"""Operations the gateway may invoke on this device, inside the folders the owner allowed.

The owner allows folders with ``mantle device allow PATH``. Every path an operation touches,
including a command's working directory, must resolve (after following links) inside one of
them. With no allowed folder, file and command operations are refused.
"""

import asyncio
import base64
import json
import os
import platform
import socket
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from mantle_protocol.model_completion import (
    MODEL_COMPLETE,
    LocalCompletionRequest,
    model_id_feature,
)
from pydantic import ValidationError

from .acp import AgentError, agent_settings, available_agents, run_agent
from .brief import BriefUnavailable
from .errors import DeviceError
from .local_model import LocalModel
from .mcp import ToolRelay
from .storage import _read, atomic_write

MAX_READ = 512 * 1024
MAX_WRITE = 512 * 1024
MAX_TRANSFER = 1024 * 1024 * 1024
MAX_LIST = 1000
MAX_LINE = 4000
TAIL = 16 * 1024
MAX_TIMEOUT = 24 * 3600
FEATURES = ("invoke.v1", "call.v1", "brief.v1", "files", "shell", "acp")

type Emit = Callable[[str, str], Awaitable[None]]
type ToolCall = Callable[[str, dict[str, Any]], Awaitable[tuple[bool, str]]]
"""Send a log line: ``(level, message)``."""


class OperationError(Exception):
    """A refusal whose message is safe to show; ``code`` is a protocol error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _allowed_file(directory: Path) -> Path:
    return directory / "allowed.json"


def allowed_roots(directory: Path) -> list[Path]:
    try:
        raw = json.loads(_read(_allowed_file(directory), 64 * 1024))
    except (DeviceError, OSError, ValueError):
        return []
    return [Path(item) for item in raw if isinstance(item, str)] if isinstance(raw, list) else []


def set_allowed(directory: Path, roots: list[Path]) -> None:
    unique = sorted({str(root.expanduser().resolve()) for root in roots})
    atomic_write(_allowed_file(directory), json.dumps(unique).encode("utf-8"))


@dataclass(frozen=True, slots=True)
class _StagedFile:
    target: Path
    temporary: Path
    overwrite: bool


@dataclass(slots=True)
class Operations:
    directory: Path
    """The client's configuration directory, where ``allowed.json`` lives."""

    local_model: LocalModel | None = field(default_factory=LocalModel.from_environment)
    _staged: dict[UUID, _StagedFile] = field(default_factory=dict, init=False)

    def features(self) -> tuple[str, ...]:
        return (
            FEATURES
            if self.local_model is None
            else (
                *FEATURES,
                MODEL_COMPLETE,
                model_id_feature(self.local_model.model),
            )
        )

    def close_transfers(self) -> None:
        for upload in self._staged.values():
            with suppress(OSError):
                upload.temporary.unlink(missing_ok=True)
        self._staged.clear()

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

    async def run(
        self, op: str, args: dict[str, Any], emit: Emit, call: ToolCall | None = None
    ) -> object:
        if op == "agent.run":
            try:
                return await self.agent(args, emit, call)
            except FileNotFoundError:
                raise OperationError("not_found", "No such file or folder") from None
            except PermissionError:
                raise OperationError(
                    "forbidden", "The device user cannot access that path"
                ) from None
        handler = {
            "system.info": self.info,
            "files.list": self.list_files,
            "files.read": self.read_file,
            "files.write": self.write_file,
            "shell.exec": self.execute,
            MODEL_COMPLETE: self.complete_model,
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
        try:
            request = LocalCompletionRequest.model_validate(args)
        except ValidationError:
            raise OperationError("validation_failed", "Invalid local model request") from None
        if request.model_id != model_id_feature(self.local_model.model):
            raise OperationError("provider_unavailable", "The configured device model changed")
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
            "agents": available_agents(self.directory),
        }

    async def list_files(self, args: dict[str, Any], emit: Emit) -> object:
        folder = self._inside(args.get("path"), granted_root=args.get("allowed_root"))
        if not folder.is_dir():
            raise OperationError("validation_failed", "The path is not a folder")
        entries = []
        for entry in sorted(folder.iterdir(), key=lambda e: e.name)[:MAX_LIST]:
            try:
                info = entry.lstat()
            except OSError:
                continue
            kind = "dir" if entry.is_dir() else "link" if entry.is_symlink() else "file"
            entries.append(
                {"name": entry.name, "kind": kind, "size": info.st_size, "mtime": info.st_mtime}
            )
        return {"path": str(folder), "entries": entries, "truncated": len(entries) >= MAX_LIST}

    async def read_file(self, args: dict[str, Any], emit: Emit) -> object:
        path = self._inside(args.get("path"), granted_root=args.get("allowed_root"))
        offset = int(args.get("offset", 0))
        length = min(int(args.get("length", MAX_READ)), MAX_READ)
        if offset < 0 or length < 0 or not path.is_file():
            raise OperationError("validation_failed", "Read a file with a non-negative range")
        with path.open("rb") as handle:
            info = os.fstat(handle.fileno())
            handle.seek(offset)
            data = handle.read(length)
        return {
            "path": str(path),
            "size": info.st_size,
            "version": f"{info.st_ino}:{info.st_mtime_ns}",
            "offset": offset,
            "data": base64.b64encode(data).decode("ascii"),
            "eof": offset + len(data) >= info.st_size,
        }

    async def write_file(self, args: dict[str, Any], emit: Emit) -> object:
        path = self._inside(
            args.get("path"), must_exist=False, granted_root=args.get("allowed_root")
        )
        try:
            data = base64.b64decode(str(args.get("data", "")), validate=True)
        except ValueError:
            raise OperationError("validation_failed", "Data must be base64") from None
        if len(data) > MAX_WRITE:
            raise OperationError("validation_failed", "Write at most 512 KiB at a time")
        mode = args.get("mode", "create")
        if args.get("transfer_id") is not None:
            return self._write_transfer(path, mode, data, args)
        if mode not in ("create", "overwrite", "append"):
            raise OperationError("validation_failed", "Unknown write mode")
        path.parent.mkdir(parents=True, exist_ok=True)
        file_mode = {"create": "xb", "overwrite": "wb", "append": "ab"}[mode]
        try:
            with path.open(file_mode) as handle:
                handle.write(data)
        except FileExistsError:
            raise OperationError("already_exists", "The file already exists") from None
        return {"path": str(path), "written": len(data)}

    def _write_transfer(
        self, path: Path, mode: object, data: bytes, args: dict[str, Any]
    ) -> dict[str, object]:
        try:
            identity = UUID(str(args.get("transfer_id")))
        except ValueError:
            raise OperationError("validation_failed", "Invalid transfer id") from None
        upload = self._staged.get(identity)
        if upload is not None and upload.target != path:
            raise OperationError("validation_failed", "The transfer destination changed")
        if mode == "abort":
            if upload is not None:
                upload.temporary.unlink(missing_ok=True)
                del self._staged[identity]
            return {"path": str(path), "written": 0}
        offset = args.get("offset")
        if mode not in ("stage", "commit") or type(offset) is not int or offset < 0:
            raise OperationError("validation_failed", "Invalid transfer mode or offset")
        if offset + len(data) > MAX_TRANSFER:
            raise OperationError("too_large", "The file exceeds 1 GiB")
        if mode == "stage" and upload is None and offset == 0:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=".mantle-", delete=False
            ) as temp:
                upload = _StagedFile(path, Path(temp.name), args.get("overwrite") is True)
            self._staged[identity] = upload
        if upload is None or upload.temporary.stat().st_size != offset:
            raise OperationError("validation_failed", "The transfer offset changed")
        if mode == "stage":
            with upload.temporary.open("ab") as handle:
                handle.write(data)
            return {"path": str(path), "written": len(data)}
        try:
            if upload.overwrite:
                upload.temporary.replace(path)
            else:
                os.link(upload.temporary, path)
                upload.temporary.unlink()
        except FileExistsError:
            raise OperationError("already_exists", "The file already exists") from None
        del self._staged[identity]
        return {"path": str(path), "written": offset}

    async def agent(self, args: dict[str, Any], emit: Emit, call: ToolCall | None = None) -> object:
        granted_root = args.get("allowed_root")
        cwd = self._inside(args.get("cwd"), granted_root=granted_root)
        if not cwd.is_dir():
            raise OperationError("validation_failed", "The working folder does not exist")
        name = str(args.get("agent", ""))
        settings = agent_settings(self.directory).get(name)
        if settings is None:
            raise OperationError("not_found", f"No agent named {name} on this device")
        command, mcp = settings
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
        session = args.get("session_id")
        fallback = args.get("fallback_prompt")
        try:
            async with AsyncExitStack() as stack:
                servers: list[dict[str, object]] = []
                if mcp and call is not None:
                    relay = await stack.enter_async_context(ToolRelay(call))
                    servers.append(relay.server_spec())
                return await run_agent(
                    command,
                    cwd,
                    prompt,
                    lambda raw: self._inside(raw, must_exist=False, granted_root=granted_root),
                    emit,
                    session_id=session if isinstance(session, str) else None,
                    fallback_prompt=fallback if isinstance(fallback, str) else None,
                    timeout=min(float(args.get("timeout_s", 3600)), MAX_TIMEOUT),
                    mcp_servers=servers,
                    brief=brief,
                    fallback_brief=fallback_brief,
                    via_file=not mcp,
                )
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

    async def execute(self, args: dict[str, Any], emit: Emit) -> object:
        cwd = self._inside(args.get("cwd"), granted_root=args.get("allowed_root"))
        if not cwd.is_dir():
            raise OperationError("validation_failed", "The working folder does not exist")
        timeout = min(float(args.get("timeout_s", 600)), MAX_TIMEOUT)
        argv = args.get("argv")
        command = args.get("command")
        env = {**os.environ, **{str(k): str(v) for k, v in (args.get("env") or {}).items()}}
        if isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv):
            process = await asyncio.create_subprocess_exec(
                *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=sys.platform != "win32",
            )  # fmt: skip
        elif isinstance(command, str) and command.strip():
            process = await asyncio.create_subprocess_shell(
                command, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=sys.platform != "win32",
            )  # fmt: skip
        else:
            raise OperationError("validation_failed", "Give argv (a list) or a command")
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
        while line := await stream.readline():
            tail = tails[name]
            tail.extend(line)
            del tail[:-TAIL]
            text = line.decode("utf-8", "replace").rstrip("\r\n")[:MAX_LINE]
            if text:
                await emit("error" if name == "stderr" else "info", text)

    timed_out = False
    try:
        await asyncio.wait_for(
            asyncio.gather(
                pump("stdout", process.stdout), pump("stderr", process.stderr), process.wait()
            ),
            timeout,
        )
    except TimeoutError:
        timed_out = True
        _stop(process)
        await process.wait()
    except asyncio.CancelledError:
        _stop(process)
        await process.wait()
        raise
    return {
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "duration_s": round(time.monotonic() - started, 3),
        "stdout_tail": tails["stdout"].decode("utf-8", "replace"),
        "stderr_tail": tails["stderr"].decode("utf-8", "replace"),
    }


def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        if sys.platform != "win32":
            os.killpg(process.pid, 9)
        else:
            process.kill()
    except ProcessLookupError:
        pass
