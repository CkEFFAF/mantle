"""Remote sessions: a terminal, a browser or the desktop of a device, for its owner (0014 §3.5).

A session is opened after a fresh confirmation, lives in this process, and is served to one page
at a time. The page may come back after a short break, and so may the device. Input and pictures
only pass through: they are neither stored nor logged.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext

type Kind = Literal["terminal", "browser", "desktop"]
type Reason = Literal["closed", "idle", "expired", "left", "device_offline", "device_ended"]

FEATURE = "remote.v1"
IDLE = timedelta(minutes=15)
LONGEST = timedelta(hours=2)
AWAY_S = 60.0
"""How long a page or a device may be gone before its session ends."""
CHECK_S = 60.0
READ_TIMEOUT_S = 40.0
PER_USER = 8
MAX_BATCH = 200
MAX_WAITING = 4000
MAX_MESSAGE = 400_000


class Away(Exception):
    """The device is not connected right now."""


class Gone(Exception):
    """The page closed its connection."""


class SignedOut(Exception):
    """The login session behind the page has ended or was renewed."""


@dataclass(frozen=True, slots=True)
class Answer:
    ok: bool
    data: JsonValue = None
    code: str | None = None
    message: str | None = None


class Call(Protocol):
    async def __call__(
        self,
        ctx: TenantContext,
        device: UUID,
        op: str,
        args: dict[str, JsonValue],
        timeout_s: float,
    ) -> Answer: ...


class Page(Protocol):
    """The browser's end of the connection."""

    async def receive(self) -> str:
        """The next message; ``Gone`` once the page left."""

    async def send(self, text: str) -> None: ...


@dataclass(slots=True, eq=False)
class RemoteSession:
    id: UUID
    ctx: TenantContext
    device_id: UUID
    kind: Kind
    handle: str
    started: datetime
    used: datetime
    written: int = 0
    seen: int = 0
    ended: Reason | None = None
    page: object | None = None
    leaving: asyncio.Task[None] | None = None
    waiting: list[JsonValue] = field(default_factory=list)
    sending: list[JsonValue] = field(default_factory=list)
    """The batch on its way. It stays the same until the device confirmed its number."""
    jobs: list[asyncio.Task[Reason | None]] = field(default_factory=list)


type Record = Callable[[RemoteSession, Reason | None], Awaitable[None]]


def refusal(answer: Answer) -> MantleError:
    """Why a session did not open, in codes the page has words for."""
    if answer.code == "forbidden" and answer.message in ("off", "ask", "missing", "root"):
        return MantleError(
            ErrorCode.STATE_CONFLICT,
            "The device does not offer this",
            status_code=409,
            details={"reason": answer.message},
        )
    if answer.code == "rate_limited":
        return MantleError(
            ErrorCode.RATE_LIMITED, "Too many remote sessions on this device", status_code=429
        )
    if answer.code == "validation_failed":
        return MantleError(ErrorCode.VALIDATION_FAILED, "Invalid session options", status_code=422)
    return MantleError(ErrorCode.DEVICE_UNAVAILABLE, "The session did not start", status_code=502)


class RemoteSessions:
    def __init__(
        self, call: Call, record: Record, clock: Clock, ids: IdSource, *, away_s: float = AWAY_S
    ) -> None:
        self._call = call
        self._record = record
        self._clock = clock
        self._ids = ids
        self._away_s = away_s
        self._open: dict[UUID, RemoteSession] = {}

    async def open(
        self, ctx: TenantContext, device_id: UUID, kind: Kind, options: dict[str, JsonValue]
    ) -> RemoteSession:
        if sum(s.ctx.user_id == ctx.user_id for s in self._open.values()) >= PER_USER:
            raise MantleError(
                ErrorCode.RATE_LIMITED, "Too many remote sessions are open", status_code=429
            )
        answer = await self._call(ctx, device_id, "remote.open", {**options, "kind": kind}, 40)
        handle = answer.data.get("handle") if isinstance(answer.data, dict) else None
        if not answer.ok or not isinstance(handle, str):
            raise refusal(answer)
        now = self._clock.now()
        session = RemoteSession(self._ids(), ctx, device_id, kind, handle, now, now)
        try:
            await self._record(session, None)
        except BaseException:
            # What cannot be recorded does not run.
            await self._close_there(session)
            raise
        self._open[session.id] = session
        self._leave(session)
        return session

    def find(self, user_id: UUID, session_id: UUID) -> RemoteSession | None:
        session = self._open.get(session_id)
        return session if session is not None and session.ctx.user_id == user_id else None

    async def end(self, session: RemoteSession, reason: Reason) -> None:
        if self._open.pop(session.id, None) is None:
            return
        session.ended = reason
        if session.leaving is not None and session.leaving is not asyncio.current_task():
            session.leaving.cancel()
        await self._close_there(session)
        await self._record(session, reason)

    async def _close_there(self, session: RemoteSession) -> None:
        # The device also ends a session by itself once nobody reads it.
        with suppress(Away, TimeoutError):
            await self._call(
                session.ctx, session.device_id, "remote.close", {"handle": session.handle}, 10
            )

    def _leave(self, session: RemoteSession) -> None:
        async def later() -> None:
            await asyncio.sleep(self._away_s)
            await self.end(session, "left")

        if session.leaving is not None:
            session.leaving.cancel()
        session.leaving = asyncio.create_task(later())

    def _overdue(self, session: RemoteSession) -> Reason | None:
        now = self._clock.now()
        if now - session.started >= LONGEST:
            return "expired"
        return "idle" if now - session.used >= IDLE else None

    async def serve(
        self, session: RemoteSession, page: Page, signed_in: Callable[[], Awaitable[bool]]
    ) -> None:
        """Carry a session until the page leaves or the session ends."""
        if session.leaving is not None:
            session.leaving.cancel()
            session.leaving = None
        for job in session.jobs:  # A page that opens the session again takes it over.
            job.cancel()
        await asyncio.gather(*session.jobs, return_exceptions=True)
        session.page = page
        typed = asyncio.Event()
        if session.waiting or session.sending:
            typed.set()
        jobs = [
            asyncio.create_task(job)
            for job in (
                self._listen(session, page, typed),
                self._write(session, typed),
                self._read(session, page),
                self._watch(session, signed_in),
            )
        ]
        session.jobs = jobs
        reason: Reason | None = None
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                with suppress(Gone, SignedOut, asyncio.CancelledError):
                    reason = reason or job.result()
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            if session.page is page:
                session.page = None
                if reason is None and session.id in self._open:
                    self._leave(session)
        if reason is not None:
            with suppress(Gone):
                await page.send(json.dumps({"t": "end", "reason": reason}))
            await self.end(session, reason)

    async def _listen(
        self, session: RemoteSession, page: Page, typed: asyncio.Event
    ) -> Reason | None:
        while True:
            raw = await page.receive()
            try:
                message = json.loads(raw) if len(raw) <= MAX_MESSAGE else None
            except ValueError:
                message = None
            if not isinstance(message, dict):
                raise Gone
            if message.get("close") is True:
                return "closed"
            items = message.get("items")
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise Gone
            if len(session.waiting) + len(items) > MAX_WAITING:
                raise Gone
            session.used = self._clock.now()
            session.waiting.extend(items)
            typed.set()

    async def _write(self, session: RemoteSession, typed: asyncio.Event) -> Reason | None:
        while True:
            await typed.wait()
            typed.clear()
            while session.sending or session.waiting:
                if not session.sending:
                    session.sending = session.waiting[:MAX_BATCH]
                    del session.waiting[:MAX_BATCH]
                count = session.written + 1
                args: dict[str, JsonValue] = {
                    "handle": session.handle,
                    "n": count,
                    "items": session.sending,
                }
                answer = await self._reach(session, "remote.write", args, 20)
                if answer is None:
                    return "device_offline"
                # Numbered on the device too, so a repeated batch after a break counts once.
                session.written, session.sending = count, []
                if not answer.ok and answer.code == "not_found":
                    return "device_ended"

    async def _read(self, session: RemoteSession, page: Page) -> Reason | None:
        while True:
            args: dict[str, JsonValue] = {"handle": session.handle, "ack": session.seen}
            answer = await self._reach(session, "remote.read", args, READ_TIMEOUT_S, page)
            if answer is None:
                return "device_offline"
            data = answer.data if answer.ok and isinstance(answer.data, dict) else {}
            if not data or "ended" in data:
                return "device_ended"
            events, number = data.get("events"), data.get("seq")
            if isinstance(events, list) and isinstance(number, int):
                await page.send(json.dumps({"events": events}, separators=(",", ":")))
                session.seen = number

    async def _reach(
        self,
        session: RemoteSession,
        op: str,
        args: dict[str, JsonValue],
        timeout_s: float,
        page: Page | None = None,
    ) -> Answer | None:
        """Ask the device, waiting for it to come back if it is away for a moment."""
        told = False
        loop = asyncio.get_running_loop()
        until = loop.time() + self._away_s
        while True:
            try:
                answer = await self._call(session.ctx, session.device_id, op, args, timeout_s)
            except Away:
                if loop.time() >= until:
                    return None
                if page is not None and not told:
                    told = True
                    await page.send(json.dumps({"t": "waiting"}))
                await asyncio.sleep(min(1.0, self._away_s / 4))
                continue
            if told and page is not None:
                await page.send(json.dumps({"t": "back"}))
            return answer

    async def _watch(
        self, session: RemoteSession, signed_in: Callable[[], Awaitable[bool]]
    ) -> Reason | None:
        checked = 0.0
        while True:
            await asyncio.sleep(1.0)
            checked += 1.0
            if reason := self._overdue(session):
                return reason
            if checked >= CHECK_S:
                checked = 0.0
                if not await signed_in():
                    raise SignedOut
