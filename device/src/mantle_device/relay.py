"""An explicitly allowed OpenSSH alias connects a pre-enrolled device to its gateway.

No password, identity, arbitrary address, executable or shell input comes from the network.
The target uses its own Mantle credential and validates the original TLS hostname.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from .files import OperationError
from .storage import Configuration, atomic_write

FEATURE = "relay.v1"
_ALIAS = re.compile("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}")


def allowed(directory: Path) -> dict[str, tuple[int, str]]:
    try:
        raw = json.loads((directory / "relays.json").read_text("utf8"))
        return {
            s: (p[0], str(UUID(p[1])))
            for s, p in raw.items()
            if _ALIAS.fullmatch(s)
            and isinstance(p, list)
            and len(p) == 2
            and type(p[0]) is int
            and 1024 <= p[0] <= 65535
            and isinstance(p[1], str)
        }
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def configure(directory: Path, alias: str, port: int | None, target: UUID | None = None) -> None:
    if not _ALIAS.fullmatch(alias) or (port is not None and not 1024 <= port <= 65535):
        raise ValueError("Invalid SSH alias or unprivileged port")
    entries = allowed(directory)
    if port is None:
        entries.pop(alias, None)
    else:
        if target is None:
            raise ValueError("Target is required")
        entries[alias] = (port, str(target))
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write(directory / "relays.json", json.dumps(entries).encode())


def command(
    endpoint: str, alias: str, port: int, link: UUID, target: UUID, upstream: int | None = None
) -> list[str]:
    uri = urlsplit(endpoint)
    if (
        uri.scheme != "wss"
        or not uri.hostname
        or uri.username is not None
        or not _ALIAS.fullmatch(alias)
        or not 1024 <= port <= 65535
    ):
        raise OperationError("forbidden", "Invalid relay settings")
    host = "127.0.0.1" if upstream else uri.hostname
    if ":" in host:
        host = f"[{host}]"
    return [
        "ssh",
        "-T",
        "-a",
        "-x",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=2",
        "-R",
        f"127.0.0.1:{port}:{host}:{upstream or uri.port or 443}",
        alias,
        "mantle",
        "device",
        "run",
        "--via-port",
        str(port),
        "--expected-device",
        target.hex,
        "--via-link",
        link.hex,
    ]


async def _stop(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            # The client exited between checking returncode and terminating it.
            return


@dataclass(slots=True)
class Relays:
    directory: Path
    upstream: int | None = None
    _closed: set[UUID] = field(default_factory=set)
    _active: dict[UUID, tuple[str, tuple[int, str], asyncio.subprocess.Process]] = field(
        default_factory=dict
    )
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _watch: asyncio.Task[None] | None = None

    async def _sweep(self) -> None:
        while self._active:
            await asyncio.sleep(2)
            async with self._lock:
                permissions = allowed(self.directory)
                for link, (name, port, proc) in list(self._active.items()):
                    if proc.returncode is not None or permissions.get(name) != port:
                        self._active.pop(link)
                        await _stop(proc)

    async def close(self) -> None:
        async with self._lock:
            if self._watch is not None:
                self._watch.cancel()
                await asyncio.gather(self._watch, return_exceptions=True)
            await asyncio.gather(*(_stop(p) for _, _, p in self._active.values()))
            self._active.clear()

    async def run(self, op: str, args: dict[str, Any]) -> dict[str, bool]:
        try:
            link = UUID(str(args.get("link")))
        except ValueError:
            raise OperationError("validation_failed", "Invalid link") from None
        async with self._lock:
            existing = self._active.get(link)
            if op == "relay.close":
                self._closed.add(link)
                if existing:
                    self._active.pop(link)
                    await _stop(existing[2])
                return {"active": False}
            alias = args.get("alias")
            if (
                link in self._closed
                or not isinstance(alias, str)
                or not (port := allowed(self.directory).get(alias))
                or port[1] != args.get("target")
            ):
                raise OperationError("forbidden", "Allow this alias on the relay first")
            if existing and existing[2].returncode is None:
                return {"active": existing[:2] == (alias, port)}
            if op == "relay.probe":
                return {"active": False}
            if op != "relay.open" or len(self._active) >= 8:
                raise OperationError("forbidden", "Relay unavailable")
            args_list = command(
                Configuration(self.directory).load().device_endpoint,
                alias,
                port[0],
                link,
                UUID(port[1]),
                self.upstream,
            )
            try:
                proc = await asyncio.create_subprocess_exec(
                    *args_list,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError:
                raise OperationError("service_unavailable", "SSH client unavailable") from None
            self._active[link] = (alias, port, proc)
            if not self._watch or self._watch.done():
                self._watch = asyncio.create_task(self._sweep())
            return {"active": True}
