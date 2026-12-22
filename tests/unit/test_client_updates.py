"""Which devices are handed the signed client release, and what is left alone."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid5

import pytest
from mantle_protocol import ErrorCode, ErrorPayload, ResultPayload

from mantle.fabric.links import DeviceUnavailable, RoutedDevice
from mantle.gateway.client_updates import (
    UPDATE_FEATURE,
    ClientRelease,
    ClientUpdates,
    UpdateRefused,
    load_release,
    version_key,
)

OWNER, DEVICE, BEHIND = UUID(int=1), UUID(int=2), UUID(int=3)
RELEASE = ClientRelease(version="0.3.10", manifest="bQ==", signature="cw==", wheels=("dw==",))


class Clock:
    at = datetime(2026, 12, 22, tzinfo=UTC)

    def now(self) -> datetime:
        return self.at


class Links:
    def __init__(self) -> None:
        self.features = {DEVICE: frozenset({UPDATE_FEATURE})}
        self.at = UUID(int=100)
        self.busy: list[RoutedDevice] = []
        self.state: dict[str, Any] = {"version": "0.3.9", "auto": True, "waiting": None}
        self.trouble: Exception | None = None
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def online(self, owner: UUID, device: UUID) -> frozenset[str] | None:
        return self.features.get(device) if owner == OWNER else None

    def connected(self) -> list[tuple[UUID, UUID, frozenset[str]]]:
        return [(OWNER, device, features) for device, features in self.features.items()]

    def connection(self, owner: UUID, device: UUID) -> UUID:
        return self.at

    def routed(self) -> list[RoutedDevice]:
        return self.busy

    async def invoke(self, owner: UUID, device: UUID, op: str, args: Any, **_: Any) -> Any:
        self.asked.append((op, args))
        if self.trouble:
            raise self.trouble
        if op == "client.update":
            if self.state.get("refuse"):
                error = ErrorPayload(code=ErrorCode.STATE_CONFLICT, message="no")
                return ResultPayload(ok=False, error=error)
            self.state["waiting"] = args["version"]
        return ResultPayload(ok=True, data=self.state)


type Parts = tuple[Links, Clock, ClientUpdates]


@pytest.fixture
def parts() -> Parts:
    links, clock = Links(), Clock()
    numbers = iter(range(1000))
    ids = lambda: uuid5(OWNER, str(next(numbers)))  # noqa: E731
    return links, clock, ClientUpdates(links, clock, ids, RELEASE)  # type: ignore[arg-type]


async def known(owner: UUID, device: UUID) -> Any:
    return SimpleNamespace(revoked_at=None)


async def round_of(updates: ClientUpdates, find: Any = known) -> None:
    await updates.tick(find)
    if updates._work:
        await updates._work


def ops(links: Links) -> list[str]:
    return [op for op, _ in links.asked]


def test_versions_compare_as_numbers() -> None:
    assert version_key("0.3.10") > version_key("0.3.9") > version_key("0.1.0")
    for odd in (None, 3, "", "1", "1.x", "1.2.3.4.5", "0.³"):
        assert version_key(odd) == ()


def test_a_release_is_read_or_ignored(tmp_path: Path) -> None:
    assert load_release(None) is None and load_release(tmp_path) is None
    file = tmp_path / "client.json"
    file.write_text(json.dumps({**RELEASE.model_dump(), "note": "extra"}))
    assert load_release(tmp_path) == RELEASE
    odd = (b"no", b"\xff", b"{}", json.dumps({**RELEASE.model_dump(), "version": "x"}).encode())
    for text in (*odd, b" " * 980_001):
        file.write_bytes(text)
        assert load_release(tmp_path) is None


async def test_an_older_client_gets_the_release_once(parts: Parts) -> None:
    links, clock, updates = parts
    await round_of(updates)
    assert ops(links) == ["client.status", "client.update"]
    assert links.asked[1][1] == {**RELEASE.args(), "asked": False}
    await round_of(updates)  # The same connection is not asked again soon.
    assert len(links.asked) == 2
    clock.at += timedelta(hours=1)
    await round_of(updates)  # It still waits for its work to end.
    assert ops(links)[2:] == ["client.status"]
    links.at = UUID(int=101)
    links.state = {"version": "0.3.10"}
    await round_of(updates)
    assert ops(links)[3:] == ["client.status"]


async def test_devices_that_must_be_left_alone(parts: Parts) -> None:
    links, _, updates = parts
    links.state["auto"] = False
    await round_of(updates)
    assert ops(links) == ["client.status"]

    async def gone(owner: UUID, device: UUID) -> Any:
        return SimpleNamespace(revoked_at=Clock.at)

    links.asked.clear()
    links.at = UUID(int=101)
    await round_of(updates, gone)
    links.features = {DEVICE: frozenset({"shell"})}
    await round_of(updates)
    assert links.asked == []


async def test_a_jump_host_waits_until_the_device_behind_it_is_free(parts: Parts) -> None:
    links, _, updates = parts
    links.busy = [RoutedDevice(OWNER, BEHIND, UUID(int=4), UUID(int=5), True, None)]
    await round_of(updates)
    assert links.asked == []
    links.busy = [RoutedDevice(OWNER, BEHIND, UUID(int=4), UUID(int=5), False, None)]
    await round_of(updates)
    assert ops(links) == ["client.status", "client.update"]


@pytest.mark.parametrize("trouble", [DeviceUnavailable("gone"), TimeoutError()])
async def test_a_device_that_fails_does_not_stop_the_round(
    parts: Parts, trouble: Exception
) -> None:
    links, _, updates = parts
    links.features[BEHIND] = frozenset({UPDATE_FEATURE})
    links.trouble = trouble
    await round_of(updates)
    assert ops(links) == ["client.status"] * 2


async def test_refusals_and_no_release(parts: Parts) -> None:
    links, clock, updates = parts
    links.state["refuse"] = True
    with pytest.raises(UpdateRefused):
        await updates.send(OWNER, DEVICE, asked=True)
    assert links.asked[-1][1]["asked"] is True
    links.state = {"version": 3}
    with pytest.raises(UpdateRefused):
        await updates.status(OWNER, DEVICE)
    empty = ClientUpdates(links, clock, lambda: OWNER, None)  # type: ignore[arg-type]
    links.asked.clear()
    await round_of(empty)
    with pytest.raises(UpdateRefused):
        await empty.send(OWNER, DEVICE, asked=True)
    assert links.asked == [] and not empty.newer("0.1.0")
    await empty.close()
    await updates.close()
