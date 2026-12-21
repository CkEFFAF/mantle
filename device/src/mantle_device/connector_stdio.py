"""Single-use MCP sessions for explicitly registered, trusted local programs.

Only the device operator may configure executable paths and fixed arguments.
There is no generic JSON-RPC, environment, path or shell operation on the wire.
"""

import asyncio
import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import OperationError

_LIMIT = 512 * 1024
_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_TOOL = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(items)) != len(items):
        raise ValueError
    return dict(items)


def _program(ref: str) -> tuple[str, ...]:
    config = json.loads(os.environ.get("MANTLE_MCP_STDIO", "{}"), object_pairs_hook=_unique)
    if not isinstance(config, dict):
        raise ValueError
    argv = config.get(ref)
    if (
        not isinstance(argv, list)
        or not 1 <= len(argv) <= 64
        or not all(isinstance(v, str) and len(v) <= 4096 and "\x00" not in v for v in argv)
    ):
        raise ValueError
    path = Path(argv[0])
    if not path.is_absolute() or (
        sys.platform == "win32"
        and (path.suffix.lower() != ".exe" or argv[0].startswith(("\\\\", "//")))
    ):
        raise ValueError
    return tuple(argv)


async def _spawn(argv: tuple[str, ...]) -> asyncio.subprocess.Process:
    # Never inherit Mantle credentials, the local registry or the caller's cwd.
    return await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=_LIMIT,
        cwd=str(Path(argv[0]).parent),
        env={"SystemRoot": os.environ["SystemRoot"]} if sys.platform == "win32" else {},
        start_new_session=sys.platform != "win32",
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def _number(s: str) -> float:
    n = float(s)
    if not math.isfinite(n):
        raise ValueError
    return n


def _integer(s: str) -> int:
    n = int(s)
    if not -(2**63) <= n < 2**63:
        raise ValueError
    return n


class _Peer:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.remaining = _LIMIT

    async def request(
        self, method: str, ident: int | None, params: dict[str, Any]
    ) -> dict[str, Any]:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if ident is not None:
            msg["id"] = ident
        body = json.dumps(msg, allow_nan=False, separators=(",", ":")).encode()
        writer, reader = self.process.stdin, self.process.stdout
        if writer is None or reader is None or len(body) > 65536:
            raise ValueError
        writer.write(body + b"\n")
        await writer.drain()
        if ident is None:
            return {}
        raw = await reader.readline()
        self.remaining -= len(raw)
        if self.remaining < 0 or not raw.endswith(b"\n"):
            raise ValueError
        reply = json.loads(
            raw.decode("utf8"),
            object_pairs_hook=_unique,
            parse_constant=_number,
            parse_float=_number,
            parse_int=_integer,
        )
        if (
            not isinstance(reply, dict)
            or reply.keys() != {"jsonrpc", "id", "result"}
            or reply["jsonrpc"] != "2.0"
            or type(reply["id"]) is not int
            or reply["id"] != ident
            or not isinstance(reply["result"], dict)
        ):
            raise ValueError
        # Reject invalid Unicode before handing a reply to the shared link.
        json.dumps(reply, ensure_ascii=False, allow_nan=False).encode()
        return reply["result"]

    async def discover(self) -> list[dict[str, Any]]:
        init = await self.request(
            "initialize",
            1,
            {
                "protocolVersion": _VERSIONS[0],
                "capabilities": {},
                "clientInfo": {"name": "Mantle", "version": "1.0"},
            },
        )
        info, caps = init.get("serverInfo"), init.get("capabilities")
        if (
            init.get("protocolVersion") not in _VERSIONS
            or not isinstance(info, dict)
            or not isinstance(info.get("name"), str)
            or not isinstance(info.get("version"), str)
            or not isinstance(caps, dict)
            or not isinstance(caps.get("tools"), dict)
        ):
            raise ValueError
        await self.request("notifications/initialized", None, {})
        cursors: set[str] = set()
        params: dict[str, Any] = {}
        tools: dict[str, dict[str, Any]] = {}
        for ident in range(2, 18):
            result = await self.request("tools/list", ident, params)
            page = result.get("tools")
            if not isinstance(page, list) or len(tools) + len(page) > 200:
                raise ValueError
            for tool in page:
                name = tool.get("name") if isinstance(tool, dict) else None
                if not isinstance(name, str) or not _TOOL.fullmatch(name) or name in tools:
                    raise ValueError
                tools[name] = {
                    k: tool[k] for k in ("name", "description", "inputSchema") if k in tool
                }
            if "nextCursor" not in result:
                return list(tools.values())
            cursor = result["nextCursor"]
            if not isinstance(cursor, str) or not 1 <= len(cursor) <= 4096 or cursor in cursors:
                raise ValueError
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise ValueError


@dataclass
class _Session:
    ref: str
    ready: asyncio.Future[list[dict[str, Any]]]
    command: asyncio.Future[dict[str, Any]]
    worker: asyncio.Task[dict[str, Any] | None]


async def _serve(
    ref: str,
    hold: bool,
    ready: asyncio.Future[list[dict[str, Any]]],
    command: asyncio.Future[dict[str, Any]],
) -> dict[str, Any] | None:
    from .operations import _stop

    try:
        argv = _program(ref)
        async with asyncio.timeout(40):
            process = await _spawn(argv)
            try:
                peer = _Peer(process)
                tools = await asyncio.wait_for(peer.discover(), 12)
                ready.set_result(tools)
                if not hold:
                    return None
                params = await asyncio.wait_for(command, 15)
                if argv != _program(ref) or params["name"] not in {tool["name"] for tool in tools}:
                    raise ValueError
                peer.remaining = _LIMIT
                return await peer.request("tools/call", 18, params)
            finally:
                await _stop(process)
                await process.wait()
    except Exception:  # noqa: BLE001 - never include paths, stdout, argv or diagnostics.
        return None
    finally:
        if not ready.done():
            ready.set_exception(OperationError("forbidden", "Device connector unavailable"))


class StdioServers:
    def __init__(self) -> None:
        self.sessions: dict[str, _Session] = {}

    def close(self) -> None:
        for row in self.sessions.values():
            row.worker.cancel()
        self.sessions.clear()

    async def run(self, op: str, args: dict[str, Any]) -> object:
        key, ref = args.get("session"), args.get("command_ref")
        keys = args.keys() - {"command_ref", "session"}
        if not (
            isinstance(key, str)
            and re.fullmatch("[a-f0-9]{32}", key)
            and isinstance(ref, str)
            and _REF.fullmatch(ref)
        ):
            raise OperationError("validation_failed", "Invalid device connector")
        row = self.sessions.get(key)
        if (
            op == "connector.open"
            and row is None
            and len(self.sessions) < 4
            and keys == {"hold"}
            and type(args["hold"]) is bool
        ):
            loop = asyncio.get_running_loop()
            ready: asyncio.Future[list[dict[str, Any]]] = loop.create_future()
            command: asyncio.Future[dict[str, Any]] = loop.create_future()
            worker = asyncio.create_task(_serve(ref, args["hold"], ready, command))
            row = _Session(ref, ready, command, worker)
            self.sessions[key] = row

            def forget(done: asyncio.Task[dict[str, Any] | None]) -> None:
                if self.sessions.get(key) is row:
                    self.sessions.pop(key)
                if not ready.done():
                    ready.cancel()

            worker.add_done_callback(forget)
            try:
                tools = await ready
                if not args["hold"]:
                    await worker
                return tools
            except asyncio.CancelledError:
                worker.cancel()
                raise
        if row and row.ref == ref:
            if op == "connector.close" and not keys:
                row.worker.cancel()
                return None
            if (
                op == "connector.call"
                and row.ready.done()
                and not row.worker.done()
                and not row.command.done()
                and keys == {"name", "arguments"}
                and isinstance(args["name"], str)
                and isinstance(args["arguments"], dict)
            ):
                row.command.set_result({"name": args["name"], "arguments": args["arguments"]})
                result = await row.worker
                if result is not None:
                    return result
        raise OperationError("forbidden", "Device connector unavailable")
