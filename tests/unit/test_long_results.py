"""Long tool output reaches the model as original text, in pieces (0011 §4.8)."""

import json
from collections.abc import Mapping
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.context.service import TokenEstimator
from mantle.core.tenancy import TenantContext
from mantle.runtime.long_results import KEPT, RAW_BYTES, LongResults, pageable
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolResult
from mantle.trust.reader import RAW_TOKENS, QuarantinedReader
from tests.unit.test_agent_runtime import _reply, _run, _world

DEVICE = "device:01a2b1f0-293f-7645-8376-f8cbc55bd45b"
CALL: ToolContext = None  # type: ignore[assignment]


async def _retell(ctx: TenantContext, text: str, question: str) -> str:
    raise AssertionError("Nobody may retell this")


READER = QuarantinedReader(_retell, TokenEstimator().count)


def _result(text: str, *references: str, ok: bool = True) -> ToolResult:
    return ToolResult(text, ok=ok, trust="untrusted", references=references or (DEVICE,))


@pytest.mark.parametrize("text", ["x" * 40_000, "训练日志🙂" * 9_000, "\ud800" * 9_000])
async def test_every_piece_is_original_text_the_reader_lets_through(text: str) -> None:
    long = LongResults()
    first = long.shorten(_result(text, ok=False))
    text = text.encode("utf-8", "replace").decode()
    assert not first.ok and first.references == (DEVICE,) and first.trust == "untrusted"
    head, _, rest = first.content.partition("\n[characters ")
    assert text.startswith(head) and text.endswith(rest.partition("]\n")[2])
    pieces, offset = [head], len(head)
    while offset < len(text):
        more = await long.more(CALL, {"id": "r1", "offset": offset})
        assert (more.trust, more.references, more.ok) == ("untrusted", (DEVICE,), True)
        for shown in (first.content, more.content):
            assert await READER.read(TenantContext(UUID(int=1)), shown, (DEVICE,), "") == shown
        piece = more.content.partition("\n[more from offset ")[0]
        pieces.append(piece)
        offset += len(piece)
    assert "".join(pieces) == text


async def test_short_results_stay_and_old_ones_are_let_go() -> None:
    long = LongResults()
    short = _result("exit 0")
    assert long.shorten(short) is short
    for _ in range(KEPT + 1):
        long.shorten(_result("x" * 9_000))
    with pytest.raises(ToolError, match="Run the tool again"):
        await long.more(CALL, {"id": "r1", "offset": 0})
    with pytest.raises(ToolError, match="ends at character 9000"):
        await long.more(CALL, {"id": "r2", "offset": 9_000})


@pytest.mark.parametrize("source", ["web:example.org", "email:1", "connector:1"])
def test_outside_sources_still_go_to_the_isolated_reader(source: str) -> None:
    assert not pageable("device.run", _result("x" * 9_000, DEVICE, source))
    assert not pageable("skill.load", _result("x" * 9_000))
    assert not pageable("memory.recall", _result("x" * 9_000))
    assert pageable("device.run", _result("x" * 9_000))


@pytest.mark.parametrize("source", [DEVICE, "web:example.org"])
async def test_a_run_reads_on_without_a_second_model(source: str) -> None:
    text = "".join(f"line {i}\n" for i in range(4_000))
    asked: list[str] = []

    async def read(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        return _result(text, source)

    async def reader(
        ctx: TenantContext, content: str, sources: tuple[str, ...], question: str
    ) -> str:
        if not source.startswith("web:"):
            return await READER.read(ctx, content, sources, question)
        asked.append(content)
        return "facts"

    world = await _world(
        [
            _reply("", ("test.read", {})),
            _reply("", ("result.more", {"id": "r1", "offset": 3_000})),
            _reply("done"),
        ],
        m5=True,
        extra=(Tool("test.read", "Read", {"type": "object"}, "read", read),),
    )
    world.runtime._read_external = reader
    await _run(world)
    first, more = (call.messages[-1].content for call in world.model.calls[1:])
    assert "result.more" in [tool.name for tool in world.model.calls[0].tools]
    if asked:
        assert asked == [text[:32_000]]
        assert "facts" in first and "no longer kept" in more
    else:
        assert "line 0\n" in first and "line 3999\n" in first and "result.more" in first
        assert text[3_000:5_000] in more
    run = await world.tasks.get_run(world.handle.tenant, world.handle.run.id)
    assert run and source in run.tainted_by and "line 0" not in json.dumps(run.checkpoint)


def test_only_text_the_reader_would_not_pass_is_cut() -> None:
    count, long = TokenEstimator().count, LongResults()
    whole, longer = _result("x" * RAW_BYTES), _result("x" * (RAW_BYTES + 1))
    assert count(whole.content) <= RAW_TOKENS < count(longer.content)
    assert long.shorten(whole) is whole
    assert count(long.shorten(longer).content) <= RAW_TOKENS
