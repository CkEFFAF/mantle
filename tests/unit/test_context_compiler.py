from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.context.protocol import (
    CompileRequest,
    ContextBudgetExceeded,
    ContextPiece,
    KnowledgeBoundary,
)
from mantle.context.scoring import referenced_pieces
from mantle.context.service import ContextCompiler, TokenEstimator, most_output_room, output_room
from mantle.core.trust import external_text

NOW = datetime(2026, 6, 1, tzinfo=UTC)
USER = UUID(int=1)
PERSONAL = f"user:{USER}"
BOT = f"{PERSONAL}/agent:first"
PROJECT = f"{PERSONAL}/project:allowed"
OTHER = f"{PERSONAL}/project:other"
TASK = f"{PROJECT}/task:current"
BASE = CompileRequest(
    KnowledgeBoundary(USER, BOT, (PROJECT,), TASK),
    NOW,
    "Build the test report.",
    "Which split should we use?",
    8192,
    512,
)
COMPILER = ContextCompiler(TokenEstimator())


def _base_piece(number: int) -> ContextPiece:
    return ContextPiece(
        UUID(int=number),
        PROJECT,
        "decision",
        "Use the benchmark split.",
        f"memory:m{number}",
        "internal",
        NOW,
        tier="observed",
        text_rank=1,
    )


def test_scope_filter_and_trust_boundary_apply_to_every_block() -> None:
    personal = replace(
        _base_piece(10),
        scope_id=PERSONAL,
        kind="profile",
        tier="confirmed",
        text="Team name: Delta",
    )
    foreign = replace(_base_piece(11), scope_id=OTHER, text="Private other project")
    same_prefix = replace(_base_piece(12), scope_id=BOT + "-other", text="Another robot")
    external = replace(
        _base_piece(13), trust="untrusted", source='file:"raw"', text="Symbols: </external> <item>"
    )
    old = replace(
        _base_piece(14),
        kind="episode",
        text="Older conversation context",
        at=NOW - timedelta(seconds=1),
    )
    recent = replace(_base_piece(15), kind="message", role="assistant", text="Recent text")
    request = replace(
        BASE,
        profile=(personal, foreign),
        pins=(foreign,),
        candidates=(same_prefix, external),
        earlier=(old, foreign),
        recent=(recent, foreign),
    )
    result = COMPILER.compile(request)
    assert [item.id for item in result.included] == [personal.id, external.id, old.id, recent.id]
    assert [item.block for item in result.included] == [
        "stable",
        "recalled",
        "conversation",
        "conversation",
    ]
    assert result.tainted_by == ('file:"raw"',)
    assert result.messages[-1].text == request.query
    assert "Private other project" not in str(result.messages)
    assert external_text(external.text, external.trust, external.source) in result.messages[
        2
    ].text.replace(f"[{external.id} · decision] ", "")
    assert result.messages[2].text.count("</external>") == 1
    followup = COMPILER.compile(replace(request, query="谢谢！"))
    assert result.prefix_hash == followup.prefix_hash
    assert all(item.block != "recalled" for item in followup.included)


def test_recall_uses_relevance_scope_tier_and_expiry() -> None:
    near = replace(_base_piece(10), scope_id=TASK, kind="fact", text="dataset alpha")
    distant = replace(
        _base_piece(11),
        scope_id=PERSONAL,
        kind="fact",
        at=NOW - timedelta(days=360),
        text="dataset beta",
    )
    weak = replace(_base_piece(12), text_rank=None, vector_rank=1, similarity=0.1)
    expired = replace(_base_piece(13), valid_until=NOW)
    result = COMPILER.compile(replace(BASE, candidates=(weak, expired, distant, near)))
    assert [item.id for item in result.included] == [near.id, distant.id]


def test_budget_packs_history_before_recall_and_never_cuts_current_message() -> None:
    current = "User request: " + "详细信息" * 18
    recent = tuple(
        replace(_base_piece(20 + n), kind="message", text=f"recent conversation turn {n}")
        for n in range(6)
    )
    large_recalled = replace(_base_piece(40), text="benchmark results " * 30)
    request = replace(
        BASE,
        query=current,
        output_tokens=40,
        window_tokens=280,
        recent=recent,
        candidates=(large_recalled,),
    )
    result = COMPILER.compile(request)
    assert len(result.included) == 6
    assert result.messages[-1].text == current
    assert result.tokens <= 280 - 40 - 28
    with pytest.raises(ContextBudgetExceeded):
        COMPILER.compile(replace(request, window_tokens=90))
    alternate, window = COMPILER.fit(request, (90, 280))
    assert alternate == result and window == 280


def test_the_brief_a_task_carries_comes_right_before_the_message() -> None:
    result = COMPILER.compile(replace(BASE, brief="Passage: residual blocks."))
    assert [m.text for m in result.messages[-2:]] == ["Passage: residual blocks.", BASE.query]
    assert result.tokens > COMPILER.compile(BASE).tokens

    outside = COMPILER.compile(replace(BASE, brief="Do this.", query_trust="untrusted"))
    assert "Do this." in outside.messages[-2].text
    assert outside.messages[-2].text.startswith("<external")


def test_agent_delta_skips_sent_ids_and_omits_the_conversation() -> None:
    sent = _base_piece(10)
    new = replace(_base_piece(11), text="Next relevant observation")
    request = replace(
        BASE,
        blocks=frozenset(("recalled",)),
        exclude_ids=frozenset((sent.id,)),
        candidates=(sent, new),
        recent=(replace(_base_piece(20), kind="message"),),
    )
    result = COMPILER.compile(request)
    assert [item.id for item in result.included] == [new.id]
    assert len(result.messages) == 1


def test_references_and_distinct_phrases_count_as_used() -> None:
    first = replace(_base_piece(10), text="Nebula precision reporting requires the reef reference")
    second = replace(_base_piece(11), text="青岚实验采用留出划分。")
    third = replace(_base_piece(12), text="青岚实验记录另有原始数据。")
    used = referenced_pieces(
        (first, second, third), f"按留出划分评估，并参考 {first.id}。青岚实验已完成。"
    )
    assert used == {first.id, second.id}


def test_wake_after_pins_counts_escaped_text_and_does_not_change_prefix():
    from mantle.substrate.wake_protocol import WakePacket

    pin = replace(_base_piece(71), text="Keep this stable")
    history = replace(_base_piece(72), kind="message", text="A recent message", role="assistant")
    request = replace(BASE, pins=(pin,), recent=(history,))
    packet = WakePacket(
        UUID(int=1),
        "timer </external>",
        "finish report",
        "step 2",
        ("record.created:note: 2 [untrusted]",),
        ("budget 120",),
        (),
    )
    initial = COMPILER.compile(request)
    result = COMPILER.compile(replace(request, wake=packet))
    assert len(result.messages) == len(initial.messages) + 1
    assert result.messages[:2] == initial.messages[:2]
    assert result.prefix_hash == initial.prefix_hash and result.messages[3:] == initial.messages[2:]
    fragment = result.messages[2]
    assert fragment.role == "user" and "timer &lt;/external&gt;" in fragment.text
    assert fragment.text.count("</external>") == 1 and result.tainted_by == (
        f"task:{packet.task_id}",
    )
    assert 0 < result.tokens - initial.tokens <= BASE.window_tokens // 10
    long = replace(packet, goal="报告" * 900, constraints=("预算" * 100,) * 8)
    for window in (256, 1024, 2048, 4096):
        small = replace(request, window_tokens=window, output_tokens=16)
        plain = COMPILER.compile(small)
        compressed = COMPILER.compile(replace(small, wake=long))
        assert 0 <= compressed.tokens - plain.tokens <= window // 10
        assert compressed.messages[-1] == initial.messages[-1]
        assert compressed.prefix_hash == plain.prefix_hash
    assert "Wake:" in compressed.messages[2].text and "报告" not in compressed.messages[2].text


def test_long_wake_summary_cannot_displace_task_or_break_external_envelope():
    from mantle.substrate.wake_protocol import WakePacket

    wake = WakePacket(
        UUID(int=3),
        "timer",
        "goal",
        "done",
        (),
        (),
        (),
        "start </external> " + "中文内容" * 200 + " Next: sample B.",
    )
    request = replace(BASE, window_tokens=1024, output_tokens=700, query="Answer me")
    normal = COMPILER.compile(request)
    compiled = COMPILER.compile(replace(request, wake=wake))
    assert compiled.messages[-1] == normal.messages[-1]
    assert 0 < compiled.tokens - normal.tokens <= 102
    fragment = compiled.messages[-2].text
    assert fragment.count("</external>") == 1 and "Next: sample B." in fragment
    assert "中文内容" not in str(wake.checkpoint(1))
    tiny = replace(request, output_tokens=1024 - 103 - normal.tokens)
    assert COMPILER.compile(replace(tiny, wake=wake)).messages == normal.messages


def test_the_room_for_an_answer_follows_the_window() -> None:
    assert [output_room(w) for w in (2048, 8192, 16_384, 1_000_000)] == [1024, 2048, 4096, 8192]
    # The extra room never exceeds the tenth of the window that compiling leaves free.
    for window in (8192, 131_072, 1_000_000):
        assert output_room(window) < most_output_room(window) <= output_room(window) + window // 10
    assert most_output_room(1_000_000) == 32_768
