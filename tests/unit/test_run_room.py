"""A run may take thousands of steps, so its own earlier steps have to make room."""

from uuid import UUID

import pytest

from mantle.runtime.agent import RunHandle, RunPrompt, RunTooLong
from mantle.runtime.model import CallRef, Message, ToolDef
from mantle.runtime.run_room import KEPT, shorten
from mantle.substrate.context_protocol import ContextPiece, RecallSelection
from tests.unit.test_agent_runtime import START, _reply, _run, _status, _world


def _step(number: int, output: str = "x" * 5_000, recall: RecallSelection | None = None):  # type: ignore[no-untyped-def]
    call = CallRef(str(number), "device.run", '{"command": "ls"}')
    return (
        Message("assistant", f"step {number}", (call,)),
        Message("tool", output, tool_call_id=str(number), recall=recall),
    )


def _paired(messages: tuple[Message, ...]) -> bool:
    calls = [call.id for message in messages for call in message.tool_calls]
    return calls == [message.tool_call_id for message in messages if message.role == "tool"]


def test_old_output_goes_first_then_old_steps_and_never_the_users_words() -> None:
    steps = [message for number in range(20) for message in _step(number)]
    suffix = (*steps[:4], Message("user", "Keep the logs."), *steps[4:])
    first = shorten(suffix)
    assert first is not None and len(first) == len(suffix) and _paired(first)
    assert first[-KEPT:] == suffix[-KEPT:]
    assert all(len(m.content) < 200 for m in first[:-KEPT])

    current, rounds = first, 0
    while (shorter := shorten(current)) is not None:
        assert len(shorter) < len(current) + (rounds == 0) and _paired(shorter)
        assert any(m.content == "Keep the logs." for m in shorter)
        assert sum("left out to make room. They" in m.content for m in shorter) == 1
        current, rounds = shorter, rounds + 1
    assert rounds >= 2
    assert current[-1] == suffix[-1]


def test_recalled_memory_stays_so_it_is_checked_again() -> None:
    piece = ContextPiece(UUID(int=1), "user", "memory", "Tea.", "memory:1", "trusted", START)
    recall = RecallSelection((piece,), False)
    suffix = (*_step(0, recall=recall), *(m for n in range(1, 12) for m in _step(n)))
    current: tuple[Message, ...] = suffix
    while (shorter := shorten(current)) is not None:
        current = shorter
    assert suffix[1] in current and _paired(current)


@pytest.mark.parametrize("fits", [True, False])
async def test_a_long_run_makes_room_and_goes_on(fits: bool) -> None:
    turns = 40
    world = await _world(
        [*(_reply("", ("memory.recall", {"query": "x"})) for _ in range(turns)), _reply("Ok")]
    )
    seen: list[int] = []

    async def prepare(handle: RunHandle, query: str, tools: tuple[ToolDef, ...]) -> RunPrompt:
        head = (Message("system", "rules"), Message("user", query))

        async def refit(
            before: tuple[Message, ...], suffix: tuple[Message, ...]
        ) -> tuple[Message, ...]:
            if len(suffix) > 30 or not fits and suffix:
                raise RunTooLong
            seen.append(len(suffix))
            return (*head, *before, *suffix)

        return RunPrompt(head, refit=refit)

    world.runtime._prepare_prompt = prepare
    events = await _run(world)
    if fits:
        assert events[-1].kind == "done" and await _status(world) == ("done", "done")
        assert len(seen) == turns + 1 and max(seen) <= 30
    else:
        assert events[-1].data["code"] == "context_unavailable"
