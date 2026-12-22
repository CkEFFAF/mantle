"""Models offered by local agents: how the list is read, kept and explained when it is missing."""

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from mantle_protocol import ErrorCode
from pydantic import ValidationError
from test_agent_quotas import DEVICE, NOW, OWNER, Clock, Links

from mantle.core.executor import agent_choice, to_executor, to_runtime
from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.agent_models import ModelReader
from mantle.gateway.routes.bots import LocalAgentExecutor

LEVELS = [{"id": "low", "name": "Low"}, {"id": "max", "name": "Max"}]
LIST: dict[str, Any] = {
    "supported": True,
    "current": "opus",
    "effort": "low",
    "models": [
        {"id": "opus", "name": "Opus", "about": "Hard work", "efforts": LEVELS, "extra": 1},
        {"id": "haiku", "name": "Haiku", "efforts": []},
        {"id": "sonnet", "name": "Sonnet", "efforts": None},
    ],
}


@pytest.fixture
def parts() -> tuple[Links, Clock, ModelReader]:
    links, clock = Links(), Clock()
    links.answer = LIST
    return links, clock, ModelReader(links, clock, lambda: UUID(int=5))  # type: ignore[arg-type]


async def test_the_list_is_kept_and_renewed_only_when_asked(parts) -> None:
    links, clock, reader = parts
    first = await reader.read(OWNER, DEVICE, "claude")
    assert (first.current, first.effort, first.taken, first.trouble) == ("opus", "low", NOW, None)
    assert [m.id for m in first.models] == ["opus", "haiku", "sonnet"]
    assert [m.efforts and [e.id for e in m.efforts] for m in first.models] == [
        ["low", "max"],
        [],
        None,
    ]
    clock.at += timedelta(hours=5)
    await reader.read(OWNER, DEVICE, "claude")
    assert links.asked == [("agent.models", {"agent": "claude"})]
    await reader.read(OWNER, DEVICE, "claude", now=True)
    await reader.read(OWNER, DEVICE, "claude", now=True)
    assert len(links.asked) == 2


@pytest.mark.parametrize(
    ("answer", "trouble"),
    [
        (TimeoutError(), "slow"),
        (DeviceUnavailable("away"), "unreachable"),
        (ErrorCode.NOT_FOUND, "failed"),
        ({"supported": True, "models": [{"id": ""}]}, "failed"),
        ({"supported": False, "models": []}, "unsupported"),
    ],
)
async def test_missing_lists_are_explained(parts, answer: Any, trouble: str) -> None:
    links, clock, reader = parts
    links.answer = answer
    found = await reader.read(OWNER, DEVICE, "claude")
    assert (found.trouble, found.models) == (trouble, ())
    links.answer = LIST
    clock.at += timedelta(minutes=3)
    again = await reader.read(OWNER, DEVICE, "claude")
    assert again.trouble is None and again.models
    if trouble != "unsupported":  # The last good list outlives a later failure.
        links.answer = answer
        kept = await reader.read(OWNER, DEVICE, "claude", now=True)
        assert kept.models == again.models


def test_the_choice_is_part_of_the_executor() -> None:
    local = {"kind": "local_agent", "agent": "claude", "device_id": str(DEVICE), "cwd": "/lab"}
    chosen = LocalAgentExecutor.model_validate({**local, "model": "gpt-5[high]", "effort": "max"})
    kept = to_runtime(chosen.model_dump(mode="json", exclude_none=True))
    assert agent_choice(kept) == {"model": "gpt-5[high]", "effort": "max"}
    assert to_executor(kept)["model"] == "gpt-5[high]"
    assert agent_choice({**local, "model": None, "effort": ""}) == {}
    for bad in ("", "two words", "x" * 121, "a\nb"):
        with pytest.raises(ValidationError):
            LocalAgentExecutor.model_validate({**local, "model": bad})
