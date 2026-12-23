"""Terminal, browser and desktop sessions for the owner at the other end (0014 §3.5, W-10).

The gateway opens a session after the owner confirmed it, then reads and writes it with plain
operations. Batches are numbered both ways, so a link that drops for a moment loses nothing.
The person at this device keeps the last word: ``mantle device remote`` turns a kind off or ends
everything, and the desktop stays closed until someone allows it here.
"""

import asyncio
import json
import os
import secrets
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .errors import OperationError
from .storage import atomic_write

KINDS = ("terminal", "browser", "desktop")
WAIT_S = 20.0
UNREAD_S = 90.0
LONGEST_S = 2 * 3600
MAX_OPEN = 4
MAX_ITEMS = 256
STATE = "remote.json"


class View(Protocol):
    """One running terminal, browser or desktop."""

    ended: str | None
    """Why there will be nothing more, once that is so."""

    async def next(self) -> list[dict[str, Any]]:
        """Wait for something to show. Cancelling loses nothing."""

    async def handle(self, item: dict[str, Any]) -> None: ...

    async def close(self) -> None: ...


def refuse(message: str, code: str = "validation_failed") -> OperationError:
    return OperationError(code, message)


def number(raw: object, low: int, high: int) -> int:
    if type(raw) not in (int, float) or not low <= raw <= high:  # type: ignore[operator]
        raise refuse("Invalid number")
    return int(raw)  # type: ignore[call-overload,no-any-return]


@dataclass(frozen=True, slots=True)
class Choices:
    """What the person at this device decided. An unreadable file closes everything."""

    off: frozenset[str]
    desktop: bool
    stopped: float

    @classmethod
    def load(cls, directory: Path) -> "Choices":
        try:
            raw = json.loads((directory / STATE).read_text("utf-8"))
            return cls(
                frozenset(str(kind) for kind in raw.get("off", [])),
                raw.get("desktop") is True,
                float(raw.get("stopped", 0)),
            )
        except FileNotFoundError:
            return cls(frozenset(), False, 0)
        except (OSError, ValueError, TypeError, AttributeError):
            return cls(frozenset(KINDS), False, time.time())

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        value = {"off": sorted(self.off), "desktop": self.desktop, "stopped": self.stopped}
        atomic_write(directory / STATE, json.dumps(value).encode())

    def allows(self, kind: str) -> bool:
        return kind not in self.off and (kind != "desktop" or self.desktop)


def choose(directory: Path, kind: str, allowed: bool) -> None:
    now = Choices.load(directory)
    off = now.off - {kind} if allowed else now.off | {kind}
    desktop = allowed if kind == "desktop" else now.desktop
    Choices(off, desktop, now.stopped).save(directory)


def stop_all(directory: Path) -> None:
    now = Choices.load(directory)
    Choices(now.off, now.desktop, time.time()).save(directory)


def available(directory: Path) -> dict[str, str]:
    """For each kind: ``ready``, or what is in the way."""
    from . import remote_browser, remote_desktop, remote_terminal

    chosen = Choices.load(directory)
    found = {}
    for kind, module in (
        ("terminal", remote_terminal),
        ("browser", remote_browser),
        ("desktop", remote_desktop),
    ):
        obstacle = module.obstacle()
        if obstacle:
            found[kind] = obstacle
        elif kind in chosen.off:
            found[kind] = "off"
        elif not chosen.allows(kind):
            found[kind] = "ask"
        else:
            found[kind] = "ready"
    return found


@dataclass(slots=True)
class _Session:
    kind: str
    view: View
    started: float
    began: float
    read_at: float
    notice: Callable[[], None]
    seq: int = 0
    last: list[dict[str, Any]] | None = None
    written: int = 0
    reading: asyncio.Lock = field(default_factory=asyncio.Lock)
    writing: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass(slots=True)
class Remotes:
    directory: Path
    _open: dict[str, _Session] = field(default_factory=dict)
    _starting: int = 0
    _keeper: asyncio.Task[None] | None = None
    _asking: bool = False

    async def run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if op == "remote.status":
            return {"kinds": await asyncio.to_thread(available, self.directory)}
        if op == "remote.ask":
            return await self._ask(args)
        if op == "remote.open":
            return await self._start(args)
        handle = args.get("handle")
        session = self._open.get(handle) if isinstance(handle, str) else None
        if op == "remote.close":
            if session is not None:
                await self._end(str(handle))
            return {}
        if session is None:
            raise OperationError("not_found", "The session has ended")
        if op == "remote.read":
            return await self._read(session, args)
        if op == "remote.write":
            return await self._write(session, args)
        raise OperationError("not_found", f"This device does not offer {op}")

    def close(self) -> None:
        for handle in list(self._open):
            with suppress(RuntimeError):
                asyncio.get_running_loop().create_task(self._end(handle))

    async def _ask(self, args: dict[str, Any]) -> dict[str, Any]:
        """Ask the person sitting at this device to allow its desktop to be used from afar."""
        from . import remote_desktop

        if args.get("kind") != "desktop" or remote_desktop.obstacle():
            raise refuse("Nothing to ask for on this device", "state_conflict")
        if self._asking:
            raise refuse("The question is already on the screen", "state_conflict")
        self._asking = True
        try:
            agreed = await asyncio.to_thread(remote_desktop.ask)
            if agreed:
                await asyncio.to_thread(choose, self.directory, "desktop", True)
        finally:
            self._asking = False
        return {"allowed": agreed}

    async def _start(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = args.get("kind")
        if kind not in KINDS:
            raise refuse("Unknown kind of session")
        state = (await asyncio.to_thread(available, self.directory))[kind]
        if state != "ready":
            raise refuse(state, "forbidden")
        if len(self._open) + self._starting >= MAX_OPEN:
            raise refuse("Too many sessions on this device", "rate_limited")
        self._starting += 1
        try:
            view: View
            if kind == "terminal":
                from .remote_terminal import open_terminal

                view = await open_terminal(self.directory, args)
            elif kind == "browser":
                from .remote_browser import open_browser

                view = await open_browser(self.directory, args)
            else:
                from .remote_desktop import open_desktop

                view = await open_desktop(args)
        finally:
            self._starting -= 1
        handle, now = secrets.token_urlsafe(24), time.monotonic()
        loop = asyncio.get_running_loop()

        def stopped_here() -> None:
            loop.call_soon_threadsafe(lambda: loop.create_task(self._end(handle)))

        from .remote_desktop import show_notice

        self._open[handle] = _Session(kind, view, now, time.time(), now, show_notice(stopped_here))
        if self._keeper is None or self._keeper.done():
            self._keeper = asyncio.create_task(self._keep())
        return {"handle": handle}

    async def _keep(self) -> None:
        """End what nobody watches any more, what ran too long, and what was stopped here."""
        while self._open:
            await asyncio.sleep(1)
            chosen = await asyncio.to_thread(Choices.load, self.directory)
            now = time.monotonic()
            for handle, session in list(self._open.items()):
                if (
                    now - session.read_at > UNREAD_S
                    or now - session.started > LONGEST_S
                    or session.began <= chosen.stopped
                    or not chosen.allows(session.kind)
                ):
                    await self._end(handle)

    async def _end(self, handle: str) -> None:
        session = self._open.pop(handle, None)
        if session is None:
            return
        await asyncio.to_thread(session.notice)
        with suppress(Exception):
            await session.view.close()

    async def _read(self, session: _Session, args: dict[str, Any]) -> dict[str, Any]:
        session.read_at = time.monotonic()
        async with session.reading:
            if session.last is not None and args.get("ack") != session.seq:
                return {"seq": session.seq, "events": session.last}  # The reply was lost.
            session.last = None
            events: list[dict[str, Any]] = []
            with suppress(TimeoutError):
                async with asyncio.timeout(WAIT_S):
                    events = await session.view.next()
            session.read_at = time.monotonic()
            if events:
                session.seq += 1
                session.last = events
                return {"seq": session.seq, "events": events}
            if session.view.ended:
                return {"ended": session.view.ended}
            return {"idle": True}

    async def _write(self, session: _Session, args: dict[str, Any]) -> dict[str, Any]:
        items = args.get("items")
        if (
            not isinstance(items, list)
            or len(items) > MAX_ITEMS
            or not all(isinstance(item, dict) for item in items)
        ):
            raise refuse("Invalid input")
        async with session.writing:
            count = number(args.get("n"), 1, 2**53)
            if count <= session.written:
                return {}  # Sent twice because the first reply was lost.
            session.written = count
            for item in items:
                try:
                    await session.view.handle(item)
                except OSError:
                    raise refuse("The session has ended", "not_found") from None
        return {}


def clean_environment() -> dict[str, str]:
    """This client's settings are nobody else's business."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("MANTLE_")}
