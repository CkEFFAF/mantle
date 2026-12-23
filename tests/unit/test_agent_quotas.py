"""Plan usage reported by agents: how it is read, kept and explained when it is missing."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid5

import pytest
from mantle_protocol import ErrorCode, ErrorPayload, ResultPayload

from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.agent_quotas import QuotaReader, minutes, usual_folder

NOW = datetime(2026, 12, 22, tzinfo=UTC)
OWNER, DEVICE = UUID(int=1), UUID(int=2)
RESET = "2026-12-22T05:00:00Z"


def report(**changes: Any) -> dict[str, Any]:
    meter = {"label": "5-hour limit", "window": "PT5H", "usedPercent": 94.44, "resetsAt": RESET}
    week = {"label": "Weekly limit", "window": "P7D", "usedPercent": 130}
    pools = [{"label": "Plan", "meters": [meter, week, {"label": "no number"}]}]
    return {"supported": True, "pools": pools, **changes}


class Clock:
    at = NOW

    def now(self) -> datetime:
        return self.at


class Links:
    def __init__(self) -> None:
        self.asked: list[tuple[str, Any]] = []
        self.answer: Any = report()
        self.gate: asyncio.Event | None = None

    async def invoke(self, owner: UUID, device: UUID, op: str, args: Any, **_: Any) -> Any:
        self.asked.append((op, args))
        if self.gate:
            await self.gate.wait()
        if isinstance(self.answer, Exception):
            raise self.answer
        if isinstance(self.answer, str):
            error = ErrorPayload(code=ErrorCode.INTERNAL_ERROR, message=self.answer)
            return ResultPayload(ok=False, error=error)
        if isinstance(self.answer, ErrorCode):
            return ResultPayload(ok=False, error=ErrorPayload(code=self.answer, message="no"))
        return ResultPayload(ok=True, data=self.answer)


type Parts = tuple[Links, Clock, QuotaReader]


@pytest.fixture
def parts() -> Parts:
    links, clock = Links(), Clock()
    numbers = iter(range(1000))
    return links, clock, QuotaReader(links, clock, lambda: uuid5(OWNER, str(next(numbers))))  # type: ignore[arg-type]


async def test_windows_are_read_and_kept_for_a_while(parts: Parts) -> None:
    links, clock, reader = parts
    first = await reader.read(OWNER, DEVICE, "claude")
    assert first and first.trouble is None and first.taken == NOW
    five, week = first.windows
    assert (five.minutes, five.used_percent) == (300, 94.4)
    assert five.resets_at == datetime(2026, 12, 22, 5, tzinfo=UTC)
    assert (week.minutes, week.used_percent, week.resets_at) == (10080, 100, None)
    clock.at += timedelta(minutes=4)
    await reader.read(OWNER, DEVICE, "claude")
    assert links.asked == [("agent.quota", {"agent": "claude"})]
    await reader.read(OWNER, DEVICE, "claude", now=True)
    await reader.read(OWNER, DEVICE, "codex")
    assert len(links.asked) == 3


@pytest.mark.parametrize(
    ("answer", "trouble"),
    [
        (ErrorCode.INTERNAL_ERROR, "failed"),
        ({"pools": []}, "failed"),
        ("Authentication required", "login"),
        ("The agent exited", "exited"),
        ("error sending request for url (https://example.invalid)", "network"),
        (TimeoutError(), "slow"),
        (DeviceUnavailable("gone"), "unreachable"),
    ],
)
async def test_a_failure_keeps_the_last_numbers(parts: Parts, answer: Any, trouble: str) -> None:
    links, clock, reader = parts
    await reader.read(OWNER, DEVICE, "claude")
    links.answer = answer
    clock.at += timedelta(minutes=6)
    after = await reader.read(OWNER, DEVICE, "claude")
    assert after and after.trouble == trouble and after.windows and after.taken == NOW
    clock.at += timedelta(hours=12)
    assert (old := reader.held(DEVICE, "claude")) and not old.windows and old.taken is None


async def test_an_agent_that_cannot_tell_and_a_slow_one(parts: Parts) -> None:
    links, _, reader = parts
    links.answer = {"supported": False, "pools": []}
    found = await reader.read(OWNER, DEVICE, "old")
    assert found and found.trouble == "unsupported" and not found.windows
    links.gate = asyncio.Event()
    assert await reader.read(OWNER, DEVICE, "slow", wait_s=0) is None
    assert reader.pending(DEVICE, "slow")
    await reader.close()
    await asyncio.sleep(0)
    assert not reader.pending(DEVICE, "slow")


def test_durations() -> None:
    assert [minutes(x) for x in ("PT5H", "P7D", "P1W", "PT90M", "P1M", "", "P", "x")] == [
        300, 10080, 10080, 90, None, None, None, None
    ]  # fmt: skip


async def test_the_agent_is_told_where_it_usually_works(parts: Parts) -> None:
    links, _, reader = parts
    runs = {"kind": "acp", "device_id": str(DEVICE), "agent": "codex-local", "cwd": "c:/work/bot"}
    bots: Any = [SimpleNamespace(runtime={"kind": "native"}), SimpleNamespace(runtime=runs)]
    folder = usual_folder(bots, DEVICE, "codex-local")
    assert folder == "c:/work/bot"
    assert (
        usual_folder(bots, DEVICE, "claude") is None and usual_folder(bots, OWNER, "codex") is None
    )
    await reader.read(OWNER, DEVICE, "codex-local", folder=folder)
    assert links.asked == [("agent.quota", {"agent": "codex-local", "cwd": "c:/work/bot"})]
