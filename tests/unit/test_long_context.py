"""What a run begins with is given as it was written, not retold (0011 §4.8)."""

import asyncio
from datetime import timedelta
from uuid import UUID

from mantle.context.protocol import CompileRequest, KnowledgeBoundary
from mantle.context.service import TokenEstimator
from mantle.core.tenancy import TenantContext
from mantle.gateway.quarantine import isolate_selected
from mantle.runtime.long_results import RAW_BYTES, LongResults
from mantle.runtime.model import Message
from mantle.runtime.tool_times import SLOWEST, TOOL_TIMES, ToolTimes
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolResult
from mantle.substrate.context_protocol import ContextPiece
from mantle.trust.reader import RAW_TOKENS, QuarantinedReader
from tests.unit.test_agent_runtime import ALICE, START, _reply, _run, _world

SCOPE = f"user:{ALICE.user_id}"
REPORT = "".join(f"第 {n} 点：对照与实验相差 0.{n}。\n" for n in range(400))
CALL: ToolContext = None  # type: ignore[assignment]


def _piece(number: int, text: str, *external: str, trust: str = "untrusted") -> ContextPiece:
    return ContextPiece(
        UUID(int=number),
        SCOPE,
        "message",
        text,
        f"message:{UUID(int=number)}",
        trust,  # type: ignore[arg-type]
        START,
        external_sources=external,
    )


def _request(*recent: ContextPiece, query: str = "Go on") -> CompileRequest:
    return CompileRequest(
        KnowledgeBoundary(ALICE.user_id, SCOPE, ()),
        START,
        "",
        query,
        32_000,
        4_000,
        query_trust="untrusted",
        query_source="task:1",
        recent=recent,
    )


class Retold:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.busy = self.most = 0
        self.reader = QuarantinedReader(self.extract, TokenEstimator().count)

    async def extract(self, ctx: TenantContext, text: str, question: str) -> str:
        self.asked.append(text)
        self.busy += 1
        self.most = max(self.most, self.busy)
        await asyncio.sleep(0.01)
        self.busy -= 1
        return '{"facts":["one"]}'


async def _isolate(
    request: CompileRequest, retold: Retold, long: LongResults | None
) -> tuple[CompileRequest, dict[UUID, ContextPiece]]:
    return await isolate_selected(
        retold.reader, ALICE, request, {piece.id for piece in request.recent}, (), long
    )


async def test_a_long_report_and_request_keep_their_words() -> None:
    retold, long = Retold(), LongResults()
    request = _request(_piece(1, REPORT), _piece(2, "short"), query=REPORT + "end")
    done, originals = await _isolate(request, retold, long)
    assert not retold.asked
    first, second = done.recent
    assert first.text.startswith("第 0 点") and first.text.endswith(
        "第 399 点：对照与实验相差 0.399。\n"
    )
    assert len(first.text.encode()) <= RAW_BYTES and "result.more" in first.text
    assert (first.trust, first.source, second.text) == (
        "untrusted",
        request.recent[0].source,
        "short",
    )
    assert originals[UUID(int=1)].text == REPORT
    assert done.query.startswith("第 0 点") and done.query.endswith("end")
    kept = {(await long.more(CALL, {"id": key, "offset": 0})).references for key in ("r1", "r2")}
    assert kept == {("task:1",), (first.source,)}


async def test_the_web_is_still_read_in_isolation_and_at_the_same_time() -> None:
    retold, long = Retold(), LongResults()
    pages = [_piece(n, f"{n} " + "x" * 9_000, "web:source") for n in range(1, 7)]
    done, _ = await _isolate(_request(*pages, _piece(9, REPORT, trust="trusted")), retold, long)
    assert len(retold.asked) == 6 and retold.most == 4
    assert [piece.text for piece in done.recent[:6]] == ['{"facts":["one"]}'] * 6
    assert done.recent[6].text == REPORT
    # Without a place to read on from, as for a local agent, nothing changes.
    await _isolate(_request(_piece(1, REPORT)), retold, None)
    assert len(retold.asked) == 7


async def test_a_smaller_limit_of_the_model_is_kept() -> None:
    estimator = TokenEstimator(2.0)
    most = int((RAW_TOKENS - estimator.message_overhead) * estimator.bytes_per_token)
    assert estimator.count(LongResults().give(REPORT, ("task:1",), most)) <= RAW_TOKENS


async def test_withdrawn_text_cannot_be_read_on() -> None:
    long = LongResults()
    long.give(REPORT, ("message:1",))
    long.give(REPORT, ("message:2", "peer:x"))
    long.give(REPORT, ("task:1",))
    long.withdraw({"message:1"}, ["message:1", "message:2"])
    for key, there in (("r1", True), ("r2", False), ("r3", True)):
        try:
            await long.more(CALL, {"id": key, "offset": 0})
            assert there
        except ToolError:
            assert not there


async def test_tool_times_say_which_tool_was_slow_and_nothing_else() -> None:
    async def slow(call: ToolContext, args: object) -> ToolResult:
        world.runtime._clock.advance(timedelta(seconds=90))  # type: ignore[attr-defined]
        return ToolResult("private output")

    tool = Tool("test.slow", "Slow", {"type": "object"}, "read", slow)
    world = await _world(
        [_reply("", ("test.slow", {"q": "private words"}), ("no.such.tool", {})), _reply("done")],
        m5=True,
        extra=(tool,),
    )
    await _run(world)
    run = await world.tasks.get_run(ALICE, world.handle.run.id)
    assert run is not None
    times = run.checkpoint[TOOL_TIMES]
    assert times == {
        "tools": {"test.slow": [1, 90_000]},
        "slowest": [{"tool": "test.slow", "at": START.isoformat(), "ms": 90_000}],
    }
    again = ToolTimes(times)
    for second in range(SLOWEST + 5):
        again.add("test.slow", START, START + timedelta(seconds=second))
    saved = again.saved()
    assert saved["tools"] == {"test.slow": [16, 90_000 + 105_000]}
    assert len(saved["slowest"]) == SLOWEST  # type: ignore[arg-type]
    assert ToolTimes("broken").saved() == {"tools": {}, "slowest": []}


async def test_a_long_message_sent_while_the_bot_works_keeps_its_words() -> None:
    retold = Retold()
    world = await _world([_reply("", ("records.query", {})), _reply("done")], m5=True)

    async def said(ctx: TenantContext, message: UUID) -> Message:
        return Message("user", REPORT, trust="untrusted", references=(f"message:{message}",))

    world.runtime._read_external = retold.reader.read
    world.runtime._steering_message = said
    await world.tasks.steer(
        ALICE, UUID(int=77), world.handle.run.id, "message", UUID(int=78), START
    )
    await _run(world)
    seen = "".join(message.content for message in world.model.calls[0].messages)
    assert "第 0 点" in seen and "第 399 点" in seen and "result.more" in seen
    assert not retold.asked
