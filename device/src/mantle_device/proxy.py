"""Open a local web service, such as TensorBoard or Jupyter, through Mantle (M6-07).

The owner allows ports with ``mantle device proxy allow PORT``. The gateway may then send an
HTTP request to ``127.0.0.1:PORT`` on this device and read back the response. Nothing else is
reachable: only loopback, only allowed ports, no upgrades to WebSocket. A response larger
than one frame stays here for ``HELD_S`` seconds and is read in chunks with ``proxy.read``.
"""

import base64
import http.client
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import features
from .files import OperationError

FEATURE = features.PROXY
CHUNK = 512 * 1024
MAX_BODY = 512 * 1024
"""Largest request body the gateway may send."""
MAX_RESPONSE = 64 * 1024 * 1024
HELD_S = 120.0
MAX_HELD = 16
TIMEOUT_S = 30.0
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
    }
)
_CONFIG = "proxy.json"


def allowed_ports(directory: Path) -> list[int]:
    try:
        loaded = json.loads((directory / _CONFIG).read_text("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return []
    ports = loaded.get("ports") if isinstance(loaded, dict) else None
    if not isinstance(ports, list):
        return []
    return sorted({p for p in ports if type(p) is int and 1 <= p <= 65535})


def _mounted(directory: Path) -> set[int]:
    try:
        raw = json.loads((directory / _CONFIG).read_text("utf8")).get("mounted", [])
        return {p for p in raw if type(p) is int}
    except (OSError, ValueError, TypeError, AttributeError):
        return set()


def local_target(directory: Path, port: int, args: dict[str, Any]) -> str:
    target = args.get("target")
    if (
        not isinstance(target, str)
        or not re.fullmatch(r"/(?!/)[!-~]{0,8191}", target)
        or "\\" in target
        or "#" in target
    ):
        raise OperationError("validation_failed", "Invalid request target")
    if port in _mounted(directory):
        prefix = args.get("prefix")
        if not isinstance(prefix, str) or not re.fullmatch(
            rf"/v1/devices/[0-9a-f-]{{36}}/proxy/{port}/", prefix
        ):
            raise OperationError("validation_failed", "Missing service prefix")
        return prefix + target[1:]
    return target


def set_ports(
    directory: Path, ports: list[int], *, configure: tuple[int, bool] | None = None
) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / _CONFIG
    staged = target.with_suffix(".tmp")
    mounted = _mounted(directory).intersection(ports)
    if configure:
        port, enabled = configure
        if enabled:
            mounted.add(port)
        else:
            mounted.discard(port)
    staged.write_text(
        json.dumps({"ports": sorted(set(ports)), "mounted": sorted(mounted)}), "utf-8"
    )
    os.replace(staged, target)


@dataclass(slots=True)
class _Held:
    port: int
    body: bytes
    until: float


@dataclass(slots=True)
class LocalProxy:
    directory: Path
    held: dict[str, _Held] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _slots: threading.BoundedSemaphore = field(
        default_factory=lambda: threading.BoundedSemaphore(2)
    )

    def run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._expire()
            if op == "proxy.read":
                return self._read(args)
        if not self._slots.acquire(timeout=TIMEOUT_S):
            raise OperationError("service_unavailable", "Device web service busy")
        try:
            return self._request(args)
        finally:
            self._slots.release()

    def _expire(self) -> None:
        now = time.monotonic()
        for handle in [h for h, held in self.held.items() if held.until <= now]:
            del self.held[handle]

    def _request(self, args: dict[str, Any]) -> dict[str, Any]:
        port = args.get("port")
        if type(port) is not int or port not in allowed_ports(self.directory):
            raise OperationError(
                "forbidden", "That port is not allowed on this device (mantle device proxy allow)"
            )
        method = args.get("method")
        target = local_target(self.directory, port, args)
        if method not in _METHODS:
            raise OperationError("validation_failed", "Unsupported method")
        if (
            not isinstance(target, str)
            or not target.startswith("/")
            or target.startswith("//")
            or len(target) > 8192
            or any(c in target for c in "\r\n\x00 ")
        ):
            raise OperationError("validation_failed", "Invalid request target")
        raw_headers = args.get("headers") or []
        headers: list[tuple[str, str]] = []
        if not isinstance(raw_headers, list) or len(raw_headers) > 100:
            raise OperationError("validation_failed", "Invalid headers")
        for pair in raw_headers:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not all(isinstance(part, str) for part in pair)
                or any(c in pair[0] + pair[1] for c in "\r\n\x00")
            ):
                raise OperationError("validation_failed", "Invalid headers")
            if pair[0].lower() not in _HOP:
                headers.append((pair[0], pair[1]))
        try:
            body = base64.b64decode(str(args.get("body") or ""), validate=True)
        except ValueError:
            raise OperationError("validation_failed", "Invalid request body") from None
        if len(body) > MAX_BODY:
            raise OperationError("validation_failed", "The request body is too large")
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT_S)
        try:
            connection.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", f"127.0.0.1:{port}")
            for name, value in headers:
                connection.putheader(name, value)
            if body or method in ("POST", "PUT", "PATCH"):
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body or None)
            reply = connection.getresponse()
            content = reply.read(MAX_RESPONSE + 1)
            status = reply.status
            answer = [
                [name, value] for name, value in reply.getheaders() if name.lower() not in _HOP
            ]
        except (OSError, http.client.HTTPException):
            raise OperationError(
                "service_unavailable", f"Nothing answered on port {port} of this device"
            ) from None
        finally:
            connection.close()
        if len(content) > MAX_RESPONSE:
            raise OperationError("validation_failed", "The response is too large to open here")
        result: dict[str, Any] = {
            "status": status,
            "headers": answer,
            "size": len(content),
            "data": base64.b64encode(content[:CHUNK]).decode("ascii"),
            "handle": None,
        }
        if len(content) > CHUNK:
            with self._lock:
                if (
                    len(self.held) >= MAX_HELD
                    or sum(len(h.body) for h in self.held.values()) + len(content)
                    > 2 * MAX_RESPONSE
                ):
                    raise OperationError("service_unavailable", "Device web service busy")
                handle = secrets.token_urlsafe(18)
                self.held[handle] = _Held(port, content, time.monotonic() + HELD_S)
            result["handle"] = handle
        return result

    def _read(self, args: dict[str, Any]) -> dict[str, Any]:
        handle, offset = args.get("handle"), args.get("offset")
        held = self.held.get(handle) if isinstance(handle, str) else None
        if held is None:
            raise OperationError("not_found", "The response is no longer held")
        if held.port not in allowed_ports(self.directory):
            self.held.pop(str(handle), None)
            raise OperationError("forbidden", "Port not allowed")
        if type(offset) is not int or not 0 <= offset <= len(held.body):
            raise OperationError("validation_failed", "Invalid offset")
        chunk = held.body[offset : offset + CHUNK]
        if offset + len(chunk) >= len(held.body):
            del self.held[handle]  # type: ignore[arg-type]
        else:
            held.until = time.monotonic() + HELD_S
        return {"offset": offset, "data": base64.b64encode(chunk).decode("ascii")}
