"""Plan usage reported by agents: how it is read, kept and explained when it is missing."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid5

import pytest
from mantle_protocol import ErrorCode, ErrorPayload, ResultPayload

from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.agent_quotas import (
    QUOTA_FEATURE,
    QuotaReader,
    minutes,
    plan_used_up,
    usual_folder,
)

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


def plan(state: str = "exhausted", pool: str = "plan", **meter: Any) -> dict[str, Any]:
    full = {"label": "5-hour limit", "window": "PT5H", "usedPercent": 100, "resetsAt": RESET}
    meters = [{**full, "status": "exceeded", **meter}, {"label": "Weekly", "usedPercent": 40}]
    return {"id": pool, "label": "Plan", "state": state, "meters": meters}


CREDITS = {"id": "credits", "label": "Credits", "meters": []}


@pytest.mark.parametrize(
    ("pools", "gone"),
    [
        ([plan()], True),
        ([plan(pool="codex")], True),
        ([plan(state="")], True),  # An older Codex marks only the full window.
        ([plan(resetsAt=None)], True),
        ([plan(), {**CREDITS, "state": "exhausted"}], True),
        ([plan(), {**CREDITS, "state": "available"}], False),
        ([plan(state="available")], False),
        ([plan(state="", status="warning")], False),
        ([plan(state="available"), plan(pool="seven_day_opus")], False),
        ([plan(pool="somebody_else")], False),
        ([plan(resetsAt="2026-12-21T23:00:00Z")], False),  # Already renewed.
        ([], False),
    ],
)
async def test_only_a_plain_word_from_the_agent_counts_as_used_up(
    parts: Parts, pools: list[Any], gone: bool
) -> None:
    links, _, reader = parts
    links.answer = {"supported": True, "pools": pools}
    assert await reader.spent(OWNER, DEVICE, "claude", "/work") is gone
    assert links.asked == [("agent.quota", {"agent": "claude", "cwd": "/work"})]


async def test_a_launch_asks_again_near_the_limit_and_never_trusts_an_old_answer(
    parts: Parts,
) -> None:
    links, clock, reader = parts
    links.answer = {"supported": True, "pools": [plan()]}
    assert await reader.spent(OWNER, DEVICE, "claude", "/work")
    links.answer = {"supported": True, "pools": [plan(state="available", usedPercent=3)]}
    clock.at += timedelta(seconds=30)  # The limit was lifted meanwhile.
    assert not await reader.spent(OWNER, DEVICE, "claude", "/work")
    clock.at += timedelta(seconds=30)  # Far from the limit, a recent answer will do.
    assert not await reader.spent(OWNER, DEVICE, "claude", "/work")
    assert len(links.asked) == 2
    links.answer = {"supported": True, "pools": [plan()]}
    assert await reader.read(OWNER, DEVICE, "claude", now=True)
    links.answer = TimeoutError()
    clock.at += timedelta(seconds=30)
    assert not await reader.spent(OWNER, DEVICE, "claude", "/work")


async def test_a_device_that_cannot_tell_is_not_asked(parts: Parts) -> None:
    links, clock, _ = parts
    state = SimpleNamespace(device_clock=clock, device_ids=lambda: OWNER)
    links.answer = {"supported": True, "pools": [plan()]}
    for features, asked in ((None, 0), (frozenset({"acp"}), 0), (frozenset({QUOTA_FEATURE}), 1)):
        links.online = lambda owner, device, features=features: features  # type: ignore[attr-defined]
        found = await plan_used_up(state, links, OWNER, DEVICE, "claude", "/work")  # type: ignore[arg-type]
        assert found is bool(asked) and len(links.asked) == asked
