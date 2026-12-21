"""Bounded WebSocket sessions for explicitly allowed local services (M6-07)."""

import asyncio
import base64
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException
from websockets.typing import Subprotocol

from . import features
from .files import OperationError
from .proxy import CHUNK, MAX_HELD, allowed_ports, local_target

FEATURE = features.PROXY_SOCKET


class _Local(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        # A redirect could leave the port selected locally.
        return exc


@dataclass(slots=True)
class Sockets:
    directory: Path
    _live: dict[str, tuple[int, ClientConnection]] = field(default_factory=dict)
    _opening: int = 0

    async def close(self) -> None:
        connections = list(self._live.values())
        self._live.clear()
        await asyncio.gather(*(sock.close() for _, sock in connections), return_exceptions=True)

    async def run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        port = args.get("port")
        if type(port) is not int or (
            op != "proxy.ws.close" and port not in allowed_ports(self.directory)
        ):
            raise OperationError("forbidden", "Port not allowed")
        handle = str(args.get("handle") or "")
        try:
            if op == "proxy.ws.open":
                return await self._open(port, args)
            item = self._live.get(handle)
            if item is None or item[0] != port:
                raise OperationError("not_found", "View ended")
            sock = item[1]
            if op == "proxy.ws.close":
                self._live.pop(handle, None)
                await sock.close()
                return {}
            if op == "proxy.ws.read":
                try:
                    async with asyncio.timeout(5):
                        message = await sock.recv()
                except TimeoutError:
                    return {"idle": True}
                if isinstance(message, str):
                    return {"text": message}
                return {"binary": base64.b64encode(message).decode("ascii")}
            if op == "proxy.ws.write":
                message = args.get("text")
                if message is None and isinstance(args.get("binary"), str):
                    message = base64.b64decode(str(args["binary"]), validate=True)
                if (
                    not isinstance(message, (bytes, str))
                    or len(message.encode() if isinstance(message, str) else message) > CHUNK
                ):
                    raise OperationError("validation_failed", "Invalid WebSocket message")
                async with asyncio.timeout(5):
                    await sock.send(message)
                return {}
            raise OperationError("validation_failed", "Invalid view operation")
        except (OSError, WebSocketException, ValueError):
            if handle and (old := self._live.pop(handle, None)) is not None:
                await old[1].close()
            raise OperationError("service_unavailable", "Local WebSocket unavailable") from None

    async def _open(self, port: int, args: dict[str, Any]) -> dict[str, Any]:
        target = local_target(self.directory, port, args)
        if (
            not isinstance(target, str)
            or not re.fullmatch(r"/(?!/)[!-~]{0,8191}", target)
            or "\\" in target
            or "#" in target
        ):
            raise OperationError("validation_failed", "Invalid WebSocket target")
        if len(self._live) + self._opening >= MAX_HELD:
            raise OperationError("service_unavailable", "Too many open views")
        protocol = args.get("protocol")
        if protocol not in (None, "v1.kernel.websocket.jupyter.org"):
            raise OperationError("validation_failed", "Unsupported WebSocket protocol")
        headers = {}
        for key in ("Cookie", "Authorization"):
            value = args.get(key)
            if value is not None:
                if not isinstance(value, str) or not re.fullmatch("[ -~]{1,8192}", value):
                    raise OperationError("validation_failed", "Invalid WebSocket headers")
                headers[key] = value
        self._opening += 1
        try:
            socket = await _Local(
                f"ws://127.0.0.1:{port}{target}",
                proxy=None,
                compression=None,
                max_size=CHUNK,
                max_queue=4,
                open_timeout=5,
                close_timeout=1,
                subprotocols=[Subprotocol(protocol)] if protocol else None,
                origin=f"http://127.0.0.1:{port}",
                additional_headers=headers,
            )
        finally:
            self._opening -= 1
        handle = secrets.token_urlsafe(24)
        self._live[handle] = (port, socket)
        return {"handle": handle, "protocol": socket.subprotocol}
