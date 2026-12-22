"""Asking devices how busy they are, and what is kept when they do not answer."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid5

import pytest
from mantle_protocol import ErrorCode, ErrorPayload, ResultPayload

from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.device_loads import LoadReader, way
from mantle.substrate.devices_protocol import Device

NOW = datetime(2026, 12, 22, tzinfo=UTC)
OWNER, DEVICE = UUID(int=1), UUID(int=2)
SMI = (
    "0, NVIDIA GeForce RTX 3090, 61, 2048, 24576, 70\n1, NVIDIA GeForce RTX 3090, 0, 4, 24576, 40\n"
)
SHELL = frozenset({"shell"})


def device(**changes: Any) -> Device:
    gpus = {"accelerators": {"gpus": [{"vendor": "NVIDIA", "model": "GeForce RTX 3090"}]}}
    row = Device.__new__(Device)
    for name, value in {"id": DEVICE, "inventory": gpus, "excluded": (), **changes}.items():
        object.__setattr__(row, name, value)
    return row


class Clock:
    at = NOW

    def now(self) -> datetime:
        return self.at


class Links:
    def __init__(self) -> None:
        self.asked: list[tuple[str, Any]] = []
        self.allowed: list[str] = ["/data"]
        self.answer: Any = {"exit_code": 0, "stdout_tail": SMI}
        self.gate: asyncio.Event | None = None
        self.features = SHELL

    def connected(self) -> list[tuple[UUID, UUID, frozenset[str]]]:
        return [(OWNER, DEVICE, self.features)]

    async def invoke(self, owner: UUID, device: UUID, op: str, args: Any, **_: Any) -> Any:
        self.asked.append((op, args.get("cwd")))
        if self.gate:
            await self.gate.wait()
        answer = {"allowed": self.allowed} if op == "system.info" else self.answer
        if callable(answer):
            answer = answer(args)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, ErrorCode):
            error = ErrorPayload(code=answer, message="no")
            return ResultPayload(ok=False, error=error)
        return ResultPayload(ok=True, data=answer)


@pytest.fixture
def parts() -> tuple[Links, Clock, LoadReader]:
    links, clock = Links(), Clock()
    numbers = iter(range(1000))
    reader = LoadReader(links, clock, lambda: uuid5(OWNER, str(next(numbers))))  # type: ignore[arg-type]
    return links, clock, reader


type Parts = tuple[Links, Clock, LoadReader]


async def test_a_reading_is_kept_and_renewed_on_request(parts: Parts) -> None:
    links, clock, reader = parts
    first = await reader.read(OWNER, DEVICE, direct=False)
    assert first and first.load and len(first.load.gpus) == 2 and first.taken == NOW
    clock.at += timedelta(seconds=10)
    await reader.read(OWNER, DEVICE, direct=False)
    assert [op for op, _ in links.asked] == ["system.info", "shell.exec"]
    newer = await reader.read(OWNER, DEVICE, direct=False, now=True)
    assert newer and newer.taken == clock.at
    # The known folder is used again without asking for the list.
    assert [op for op, _ in links.asked] == ["system.info", "shell.exec", "shell.exec"]


@pytest.mark.parametrize(
    ("answer", "trouble"),
    [
        (ErrorCode.FORBIDDEN, "refused"),
        (ErrorCode.NOT_FOUND, "no_tool"),
        ({"exit_code": 9, "stdout_tail": ""}, "failed"),
        ({"exit_code": None, "timed_out": True}, "slow"),
        (TimeoutError(), "slow"),
        (DeviceUnavailable("gone"), "unreachable"),
    ],
)
async def test_a_failure_says_why_and_keeps_the_last_numbers(
    parts: Parts, answer: Any, trouble: str
) -> None:
    links, clock, reader = parts
    await reader.read(OWNER, DEVICE, direct=False)
    links.answer = answer
    clock.at += timedelta(minutes=2)
    after = await reader.read(OWNER, DEVICE, direct=False)
    assert after and after.trouble == trouble and after.load and after.taken == NOW
    clock.at += timedelta(hours=1)  # Numbers this old say nothing about now.
    assert (old := reader.held(DEVICE)) and old.load is None and old.trouble == trouble


async def test_a_folder_allowed_later_is_found(parts: Parts) -> None:
    links, clock, reader = parts
    links.allowed = []
    none = await reader.read(OWNER, DEVICE, direct=False)
    assert none and none.load is None and none.trouble == "no_folder"
    links.allowed = ["/gone", "/data"]
    links.answer = lambda args: (
        ErrorCode.NOT_FOUND if args["cwd"] == "/gone" else {"exit_code": 0, "stdout_tail": SMI}
    )
    clock.at += timedelta(seconds=5)
    found = await reader.read(OWNER, DEVICE, direct=False, now=True)
    assert found and found.load and found.trouble is None


async def test_a_slow_device_does_not_hold_the_page(parts: Parts) -> None:
    links, _, reader = parts
    links.gate = asyncio.Event()
    assert await reader.read(OWNER, DEVICE, direct=False, wait_s=0) is None
    assert reader.pending(DEVICE)
    links.gate.set()
    done = await reader.read(OWNER, DEVICE, direct=False)
    assert done and done.load and len(links.asked) == 2
    await asyncio.sleep(0)
    assert not reader.pending(DEVICE)


async def test_background_readings_are_spaced_and_skip_what_cannot_answer(parts: Parts) -> None:
    links, clock, reader = parts
    row: Device | None = device()

    async def find(owner: UUID, wanted: UUID) -> Device | None:
        return row

    await reader.tick(find)
    await reader.read(OWNER, DEVICE, direct=False)
    await reader.tick(find)
    assert len(links.asked) == 2
    clock.at += timedelta(minutes=5)
    row = device(excluded=("accelerators",))
    await reader.tick(find)
    assert len(links.asked) == 2
    links.features = frozenset({"system.status.v1"})
    links.answer = {"cpu_pct": 3, "gpus": []}
    clock.at += timedelta(minutes=5)
    await reader.tick(find)
    status = await reader.read(OWNER, DEVICE)
    assert status and status.load and status.load.cpu_pct == 3
    assert links.asked[-1][0] == "system.status"
    await reader.close()


def test_how_a_device_can_be_asked() -> None:
    row = device()
    assert way(None, row) is None
    assert way(SHELL, row) == "command"
    assert way(frozenset(), row) is None
    assert way(frozenset({"system.status.v1"}), row) == "status"
    assert way(SHELL, device(inventory={"accelerators": {"gpus": [{"vendor": "AMD"}]}})) is None
    assert way(SHELL, device(inventory={"accelerators": "?"})) is None
    assert way(SHELL, device(excluded=("accelerators",))) is None
