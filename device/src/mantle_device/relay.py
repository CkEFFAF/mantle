"""An explicitly allowed OpenSSH alias forwards enrollment or connects a registered device.

No password, identity, arbitrary address, executable or shell input comes from the network.
The target uses its own Mantle credential and validates the original TLS hostname.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from time import time
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from . import features
from .files import OperationError
from .quiet import NO_WINDOW
from .storage import Configuration, atomic_write

FEATURE = features.RELAY
ENROLL_FEATURE = features.RELAY_ENROLL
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


@dataclass(frozen=True, slots=True)
class Permit:
    alias: str
    link: UUID
    device: UUID
    expires: int


def pending(directory: Path) -> Permit | None:
    try:
        data = json.loads((directory / "relay-enrollment.json").read_text("utf8"))
        permit = Permit(data["alias"], UUID(data["link"]), UUID(data["device"]), data["expires"])
        now = time()
        if (
            _ALIAS.fullmatch(permit.alias)
            and type(permit.expires) is int
            and now < permit.expires <= now + 900
        ):
            return permit
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    return None


def prepare(directory: Path, alias: str, link: UUID) -> None:
    if not _ALIAS.fullmatch(alias) or alias in allowed(directory):
        raise ValueError("Invalid or already bound relay")
    local = Configuration(directory).load()
    if not local.server.startswith("https://"):
        raise ValueError("Enrollment requires an HTTPS gateway")
    permit = {
        "alias": alias,
        "link": str(link),
        "device": str(local.device_id),
        "expires": int(time()) + 900,
    }
    atomic_write(directory / "relay-enrollment.json", json.dumps(permit).encode())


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
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (permit := pending(directory)) and permit.alias == alias:
        (directory / "relay-enrollment.json").unlink(missing_ok=True)
    atomic_write(directory / "relays.json", json.dumps(entries).encode())


_SSH = [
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
    "-o",
    "ControlPath=none",
    "-o",
    "ControlMaster=no",
    "-o",
    "ControlPersist=no",
    "-o",
    "IgnoreUnknown=ForkAfterAuthentication",
    "-o",
    "ForkAfterAuthentication=no",
    "-o",
    "PermitLocalCommand=no",
]


_ENROLL_SSH = [*_SSH, "-o", "LogLevel=INFO", "-N"]


def enrollment_command(origin: str, permit: Permit) -> list[str]:
    uri = urlsplit(origin)
    if (
        uri.scheme != "https"
        or not uri.hostname
        or uri.username is not None
        or uri.path not in ("", "/")
        or uri.query
        or uri.fragment
        or uri.port == 0
        or not _ALIAS.fullmatch(permit.alias)
    ):
        raise OperationError("forbidden", "Invalid enrollment origin")
    host = f"[{uri.hostname}]" if ":" in uri.hostname else uri.hostname
    # No target command. Only the target's loopback may reach the configured HTTPS gateway.
    return [*_ENROLL_SSH, "-R", f"127.0.0.1:0:{host}:{uri.port or 443}", permit.alias]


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
        *_SSH,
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


async def _discard(reader: asyncio.StreamReader) -> None:
    try:
        while await reader.read(8192):
            pass
    except OSError:
        return


async def _check_alias(alias: str) -> None:
    """Inspect the effective local alias before adding the sole enrollment forward."""
    check = await asyncio.create_subprocess_exec(
        "ssh",
        "-G",
        *_ENROLL_SSH[1:],
        alias,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    assert check.stdout is not None
    try:
        seen_host = False
        unsafe = False
        async for line in check.stdout:
            # Do not retain the effective configuration or surface its contents.
            key, _, value = line.strip().partition(b" ")
            if key == b"hostname":
                seen_host = bool(value)
            if key in {b"localforward", b"dynamicforward", b"remoteforward"} or (
                key
                in {
                    b"forkafterauthentication",
                    b"clearallforwardings",
                    b"controlmaster",
                    b"controlpersist",
                    b"tunnel",
                    b"permitlocalcommand",
                }
                and value not in (b"no", b"false", b"0")
            ):
                unsafe = True
        if await check.wait() != 0 or not seen_host or unsafe:
            raise OperationError("forbidden", "Use an SSH alias without other forwards")
    finally:
        if check.returncode is None:
            await asyncio.gather(_discard(check.stdout), _stop(check))


async def _allocation(reader: asyncio.StreamReader, origin: str) -> int:
    uri = urlsplit(origin)
    destination = f"{uri.hostname}:{uri.port or 443}".encode("ascii")
    # OpenSSH reports an allocated port only after the server accepted -R ...:0.
    # Never forward raw diagnostic output to the gateway or log it locally.
    async for line in reader:
        match = re.fullmatch(
            rb"Allocated port ([0-9]{1,5}) for remote forward to (.+)", line.strip()
        )
        if match and match[2] == destination and 1024 <= (port := int(match[1])) <= 65535:
            return port
    raise OperationError("service_unavailable", "SSH did not confirm the enrollment port")


@dataclass(slots=True)
class _Tunnel:
    alias: str
    permission: tuple[int, str] | Permit
    process: asyncio.subprocess.Process
    port: int | None = None
    drain: asyncio.Task[None] | None = None

    async def stop(self) -> None:
        try:
            await _stop(self.process)
        finally:
            if self.drain is not None:
                self.drain.cancel()
                await asyncio.gather(self.drain, return_exceptions=True)


async def _open_enrollment(directory: Path, permit: Permit, origin: str) -> _Tunnel:
    argv = enrollment_command(origin, permit)
    try:
        async with asyncio.timeout(12):
            await _check_alias(permit.alias)
            if pending(directory) != permit:
                raise OperationError("forbidden", "Enrollment permission expired")
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                creationflags=NO_WINDOW,
            )
            assert proc.stderr is not None
            try:
                port = await _allocation(proc.stderr, origin)
                if proc.returncode is not None or pending(directory) != permit:
                    raise OperationError("service_unavailable", "Enrollment forward unavailable")
            except BaseException:
                await asyncio.gather(_discard(proc.stderr), _stop(proc))
                raise
            return _Tunnel(
                permit.alias, permit, proc, port, asyncio.create_task(_discard(proc.stderr))
            )
    except (OSError, ValueError, TimeoutError):
        raise OperationError("service_unavailable", "Enrollment forward unavailable") from None


@dataclass(slots=True)
class Relays:
    directory: Path
    upstream: int | None = None
    _closed: set[UUID] = field(default_factory=set)
    _active: dict[UUID, _Tunnel] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _watch: asyncio.Task[None] | None = None

    async def _expire(self) -> None:
        permissions = allowed(self.directory)
        invitation = pending(self.directory)
        for link, tunnel in list(self._active.items()):
            name, permission = tunnel.alias, tunnel.permission
            valid = (
                invitation == permission and name not in permissions
                if isinstance(permission, Permit)
                else permissions.get(name) == permission
            )
            if tunnel.process.returncode is not None or not valid:
                await tunnel.stop()
                self._active.pop(link)

    async def _sweep(self) -> None:
        while self._active:
            await asyncio.sleep(2)
            async with self._lock:
                await self._expire()

    async def _start(
        self,
        link: UUID,
        alias: str,
        permission: tuple[int, str],
        argv: list[str],
    ) -> None:
        if len(self._active) >= 8:
            raise OperationError("forbidden", "Relay unavailable")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
        except OSError:
            raise OperationError("service_unavailable", "SSH client unavailable") from None
        self._record(link, _Tunnel(alias, permission, proc))

    def _record(self, link: UUID, tunnel: _Tunnel) -> None:
        self._active[link] = tunnel
        if not self._watch or self._watch.done():
            self._watch = asyncio.create_task(self._sweep())

    async def _enroll(self, link: UUID, args: dict[str, Any]) -> dict[str, int]:
        permit = pending(self.directory)
        if (
            self.upstream is not None
            or not permit
            or link in self._closed
            or set(args) != {"link", "alias"}
            or link != permit.link
            or args["alias"] != permit.alias
            or permit.alias in allowed(self.directory)
        ):
            raise OperationError("forbidden", "Prepare this link on the relay first")
        local = Configuration(self.directory).load()
        if local.device_id != permit.device:
            raise OperationError("forbidden", "Relay registration changed")
        if existing := self._active.get(link):
            if existing.permission != permit or existing.port is None:
                raise OperationError("forbidden", "Relay already active")
            return {"port": existing.port}
        if len(self._active) >= 8:
            raise OperationError("forbidden", "Relay unavailable")
        tunnel = await _open_enrollment(self.directory, permit, local.server)
        self._record(link, tunnel)
        assert tunnel.port
        return {"port": tunnel.port}

    async def close(self) -> None:
        async with self._lock:
            if self._watch is not None:
                self._watch.cancel()
                await asyncio.gather(self._watch, return_exceptions=True)
            await asyncio.gather(*(t.stop() for t in self._active.values()))
            self._active.clear()

    async def run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            link = UUID(str(args.get("link")))
        except ValueError:
            raise OperationError("validation_failed", "Invalid link") from None
        async with self._lock:
            await self._expire()
            if op == "relay.enroll":
                return await self._enroll(link, args)
            existing = self._active.get(link)
            if op == "relay.close":
                self._closed.add(link)
                if existing:
                    await existing.stop()
                    self._active.pop(link)
                return {"active": False}
            alias = args.get("alias")
            if (
                link in self._closed
                or not isinstance(alias, str)
                or not (port := allowed(self.directory).get(alias))
                or port[1] != args.get("target")
            ):
                raise OperationError("forbidden", "Allow this alias on the relay first")
            if existing and existing.process.returncode is None:
                return {"active": existing.alias == alias and existing.permission == port}
            if op == "relay.probe":
                return {"active": False}
            if op != "relay.open":
                raise OperationError("forbidden", "Relay unavailable")
            args_list = command(
                Configuration(self.directory).load().device_endpoint,
                alias,
                port[0],
                link,
                UUID(port[1]),
                self.upstream,
            )
            await self._start(link, alias, port, args_list)
            return {"active": True}
