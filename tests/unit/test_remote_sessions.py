"""Remote sessions of the gateway against a scripted device and page (0014 §3.5)."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.fabric import remote
from mantle.fabric.remote import Answer, Away, Gone, RemoteSession, RemoteSessions

USER, OTHER, DEVICE = (UUID(int=i + 1) for i in range(3))
CTX = TenantContext(USER)


class Device:
    def __init__(self) -> None:
        self.away = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.opening = Answer(True, {"handle": "h"})
        self.items: list[Any] = []
        self.written = 0
        self.lose_reply = False
        self.seq = 0

    def ops(self) -> list[str]:
        return [op for op, _ in self.calls]

    async def __call__(
        self, ctx: TenantContext, device: UUID, op: str, args: Any, timeout_s: float
    ) -> Answer:
        if self.away:
            raise Away
        self.calls.append((op, args))
        if op == "remote.open":
            return self.opening
        if op == "remote.write":
            if args["n"] > self.written:
                self.written = args["n"]
                self.items += args["items"]
            if self.lose_reply:
                self.lose_reply = False
                raise Away
        if op == "remote.read":
            event = await self.events.get()
            if "ended" in event:
                return Answer(True, event)
            self.seq += 1
            return Answer(True, {"seq": self.seq, "events": [event]})
        return Answer(True, {})


class FakePage:
    def __init__(self) -> None:
        self.inbox: asyncio.Queue[str | None] = asyncio.Queue()
        self.sent: list[Any] = []

    async def receive(self) -> str:
        raw = await self.inbox.get()
        if raw is None:
            raise Gone
        return raw

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    def type(self, *items: Any) -> None:
        self.inbox.put_nowait(json.dumps({"items": items}))


class Bench:
    def __init__(self) -> None:
        self.device = Device()
        self.clock = FakeClock(datetime(2026, 12, 22, tzinfo=UTC))
        self.log: list[str | None] = []
        self.valid = True
        self.sessions = RemoteSessions(self.device, self.record, self.clock, uuid4, away_s=0.3)

    async def record(self, session: RemoteSession, reason: str | None) -> None:
        self.log.append(reason)

    async def open(self, kind: Any = "terminal") -> RemoteSession:
        return await self.sessions.open(CTX, DEVICE, kind, {})

    def serve(self, session: RemoteSession, page: FakePage) -> asyncio.Task[None]:
        async def signed_in() -> bool:
            return self.valid

        return asyncio.create_task(self.sessions.serve(session, page, signed_in))


@pytest.fixture
async def bench() -> AsyncIterator[Bench]:
    made = Bench()
    yield made
    for session in list(made.sessions._open.values()):
        await made.sessions.end(session, "closed")


async def until(found: Any, seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not found():
            await asyncio.sleep(0.005)


async def test_input_and_output_pass_through_and_the_end_is_recorded(bench: Bench) -> None:
    session, page = await bench.open(), FakePage()
    assert bench.log == [None]
    serving = bench.serve(session, page)
    page.type({"t": "data", "d": "ls"})
    bench.device.events.put_nowait({"t": "data", "d": "eA=="})
    await until(lambda: bench.device.items and page.sent)
    assert page.sent == [{"events": [{"t": "data", "d": "eA=="}]}]
    page.inbox.put_nowait('{"close":true}')
    await serving
    assert page.sent[-1] == {"t": "end", "reason": "closed"}
    assert bench.log == [None, "closed"] and bench.device.ops()[-1] == "remote.close"
    assert bench.sessions.find(USER, session.id) is None


async def test_only_its_owner_finds_a_session(bench: Bench) -> None:
    session = await bench.open()
    assert bench.sessions.find(USER, session.id) is session
    assert bench.sessions.find(OTHER, session.id) is None


@pytest.mark.parametrize(
    ("answer", "status", "reason"),
    [
        (Answer(False, None, "forbidden", "ask"), 409, "ask"),
        (Answer(False, None, "forbidden", "off"), 409, "off"),
        (Answer(False, None, "forbidden", "/home/secret"), 502, None),
        (Answer(False, None, "rate_limited", "x"), 429, None),
        (Answer(False, None, "validation_failed", "x"), 422, None),
        (Answer(True, {}), 502, None),
    ],
)
async def test_refusals_use_known_codes_and_leave_nothing_behind(
    bench: Bench, answer: Answer, status: int, reason: str | None
) -> None:
    bench.device.opening = answer
    with pytest.raises(MantleError) as refused:
        await bench.open()
    assert refused.value.status_code == status
    assert refused.value.details.get("reason") == reason
    assert "secret" not in str(refused.value)
    assert bench.log == [] and not bench.sessions._open


async def test_a_session_that_cannot_be_recorded_is_closed_on_the_device(bench: Bench) -> None:
    async def broken(session: RemoteSession, reason: str | None) -> None:
        raise RuntimeError

    bench.sessions._record = broken
    with pytest.raises(RuntimeError):
        await bench.open()
    assert bench.device.ops() == ["remote.open", "remote.close"]


async def test_one_person_cannot_open_sessions_without_end(bench: Bench) -> None:
    for _ in range(remote.PER_USER):
        await bench.open()
    with pytest.raises(MantleError) as many:
        await bench.open()
    assert many.value.status_code == 429


async def test_a_page_may_come_back_and_an_abandoned_session_ends(bench: Bench) -> None:
    session, first = await bench.open(), FakePage()
    serving = bench.serve(session, first)
    await until(lambda: "remote.read" in bench.device.ops())
    first.inbox.put_nowait(None)
    await serving
    second = FakePage()
    serving = bench.serve(session, second)
    bench.device.events.put_nowait({"t": "data", "d": "x"})
    await until(lambda: second.sent)
    second.inbox.put_nowait(None)
    await serving
    await until(lambda: bench.log[-1] == "left")
    assert bench.sessions.find(USER, session.id) is None


async def test_a_second_page_takes_over_at_once(bench: Bench) -> None:
    session, first, second = await bench.open(), FakePage(), FakePage()
    old = bench.serve(session, first)
    await until(lambda: "remote.read" in bench.device.ops())
    new = bench.serve(session, second)
    await asyncio.wait_for(old, 2)
    bench.device.events.put_nowait({"t": "data", "d": "x"})
    await until(lambda: second.sent)
    assert not first.sent and bench.log == [None]
    second.inbox.put_nowait('{"close":true}')
    await new


async def test_a_short_break_of_the_device_loses_and_repeats_nothing(bench: Bench) -> None:
    session, page = await bench.open(), FakePage()
    serving = bench.serve(session, page)
    bench.device.lose_reply = True
    page.type({"d": 1})
    page.type({"d": 2})
    await until(lambda: len(bench.device.items) == 2)
    assert bench.device.items == [{"d": 1}, {"d": 2}]
    bench.device.away = True
    bench.device.events.put_nowait({"t": "data", "d": "x"})
    await until(lambda: {"t": "waiting"} in page.sent)
    bench.device.away = False
    bench.device.events.put_nowait({"t": "data", "d": "y"})
    await until(lambda: {"t": "back"} in page.sent)
    page.inbox.put_nowait('{"close":true}')
    await serving


async def test_a_device_that_stays_away_ends_the_session(bench: Bench) -> None:
    session, page = await bench.open(), FakePage()
    bench.device.away = True
    await asyncio.wait_for(bench.serve(session, page), 5)
    assert page.sent[-1] == {"t": "end", "reason": "device_offline"}
    assert bench.log[-1] == "device_offline"


async def test_the_shell_ending_ends_the_session(bench: Bench) -> None:
    session, page = await bench.open(), FakePage()
    bench.device.events.put_nowait({"ended": "exited"})
    await asyncio.wait_for(bench.serve(session, page), 5)
    assert page.sent[-1] == {"t": "end", "reason": "device_ended"}


@pytest.mark.parametrize("reason", ["idle", "expired"])
async def test_idle_and_overlong_sessions_end(bench: Bench, reason: str) -> None:
    session, page = await bench.open(), FakePage()
    serving = bench.serve(session, page)
    await until(lambda: "remote.read" in bench.device.ops())
    if reason == "expired":
        bench.clock.advance(remote.LONGEST)
        page.type({"d": 1})  # Being used does not make it longer.
    else:
        bench.clock.advance(remote.IDLE - timedelta(seconds=1))
        await asyncio.sleep(1.2)
        assert not serving.done()
        bench.clock.advance(timedelta(seconds=1))
    await asyncio.wait_for(serving, 5)
    assert bench.log[-1] == reason


async def test_signing_out_cuts_the_page_off(bench: Bench, monkeypatch: Any) -> None:
    monkeypatch.setattr(remote, "CHECK_S", 1.0)
    session, page = await bench.open(), FakePage()
    bench.valid = False
    await asyncio.wait_for(bench.serve(session, page), 5)
    await until(lambda: bench.log[-1] == "left")


@pytest.mark.parametrize(
    "raw", ["x", "[]", '{"items":1}', '{"items":[1]}', '{"items":[' + "1," * 9]
)
async def test_a_page_that_talks_nonsense_is_cut_off(bench: Bench, raw: str) -> None:
    session, page = await bench.open(), FakePage()
    page.inbox.put_nowait(raw)
    await asyncio.wait_for(bench.serve(session, page), 5)
    assert not bench.device.items
