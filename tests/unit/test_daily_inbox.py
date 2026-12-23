"""Inbox service over fakes: routing, accept / edit / dismiss / undo, and rule suggestions (D-02)."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.daily.inbox import Inbox, normalize
from mantle.substrate.captures_fakes import InMemoryCaptureStore
from mantle.substrate.captures_protocol import (
    Capture,
    CaptureConflict,
    CaptureKind,
    CaptureNotFound,
    CaptureSource,
    InvalidCapture,
    RouteRule,
    RuleAction,
    RuleMatch,
)
from mantle.substrate.daily_fakes import InMemoryPlannerStore
from mantle.substrate.daily_protocol import Goal, KeyResult, Milestone, PlannerNotFound
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope

ME = TenantContext(UUID(int=5401))
THEM = TenantContext(UUID(int=5402))
NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)  # 10:00 in Shanghai
BOT = UUID(int=0x5400_0099)


def inbox(zone: str = "Asia/Shanghai", *, roster: set[UUID] | None = None) -> Inbox:
    counter = iter(range(1, 10_000))
    clock = FakeClock(NOW)
    events = InMemoryEventLog(clock)
    scopes = InMemoryScopeStore(
        events,
        [
            Scope(
                f"user:{who.user_id}",
                Owner.user(who.user_id),
                "user",
                None,
                None,
                "active",
                {},
                NOW,
                NOW,
            )
            for who in (ME, THEM)
        ],
    )

    async def zone_of(ctx: TenantContext) -> str:
        return zone

    async def member(ctx: TenantContext, bot_id: UUID) -> bool:
        return ctx == ME and bot_id in ({BOT} if roster is None else roster)

    return Inbox(
        InMemoryCaptureStore(),
        InMemoryPlannerStore(),
        InMemoryMemoryStore(events, scopes),
        lambda: UUID(int=0x5400_0000 + next(counter)),
        clock.now,
        zone_of,
        daily_member=member,
    )


def draft(
    box: Inbox,
    kind: CaptureKind = "todo",
    proposal: dict[str, Any] | None = None,
    *,
    text: str = "周五交台账",
    explicit: bool = False,
    trust: str = "internal",
    bot: UUID | None = BOT,
) -> Capture:
    return Capture(
        box.new_id(),
        kind,
        text,
        proposal or {"title": "交台账", "due": "2026-12-25"},
        CaptureSource("conversation", "c-1", "和研究伙伴的对话"),
        bot_id=bot,
        trust=trust,  # type: ignore[arg-type]
        explicit=explicit,
        dedupe_key=f"k:{text}:{kind}",
    )


async def test_submit_waits_and_accept_writes_a_todo_in_the_users_zone() -> None:
    box = inbox()
    sent = await box.submit(ME, draft(box))
    assert sent.outcome == "pending" and sent.capture is not None
    assert await box.planner.todos(ME) == []  # Nothing is written before the user says so.
    # The built-in rules exist after the first use.
    assert [r.builtin for r in await box.rules(ME)] == [
        "calendar_invite",
        "explicit_note",
        "learning_result",
    ]
    done = await box.accept(ME, sent.capture.id, sent.capture.version, zone="Asia/Shanghai")
    assert done.capture.state == "accepted" and done.capture.decided_by == "user"
    (todo,) = await box.planner.todos(ME)
    assert done.capture.result == {"kind": "todo", "id": str(todo.id)}
    assert todo.due_kind == "date" and todo.due_at is not None
    assert todo.due_at.astimezone(UTC) == datetime(2026, 12, 25, 15, 59, tzinfo=UTC)
    assert todo.source.kind == "capture" and todo.source.bot_id == BOT
    # A second accept of the same capture is a conflict, and writes nothing.
    with pytest.raises(CaptureConflict):
        await box.accept(ME, sent.capture.id, done.capture.version)
    assert len(await box.planner.todos(ME)) == 1


async def test_edit_before_accepting_and_validation() -> None:
    box = inbox()
    sent = await box.submit(
        ME,
        draft(
            box,
            "event",
            {"title": "组会", "start": "2026-12-21T15:00", "end": "2026-12-21T16:00"},
        ),
    )
    assert sent.capture is not None
    with pytest.raises(InvalidCapture):
        await box.accept(ME, sent.capture.id, 1, proposal={"title": "组会"})  # no start
    # A failed edit leaves the capture pending at its version.
    assert (await box.captures.get_capture(ME, sent.capture.id, NOW)).state == "pending"
    done = await box.accept(
        ME,
        sent.capture.id,
        1,
        proposal={"title": "组会（三楼）", "start": "2026-12-21T16:00"},
        zone="Asia/Shanghai",
    )
    assert done.capture.state == "edited"
    (event,) = await box.planner.events_between(
        ME, datetime(2026, 12, 21, tzinfo=UTC), datetime(2026, 12, 22, tzinfo=UTC)
    )
    assert event.title == "组会（三楼）" and event.starts_at == datetime(
        2026, 12, 21, 8, tzinfo=UTC
    )
    for kind, bad in (
        ("todo", {"title": ""}),
        ("todo", {"title": "x", "priority": 9}),
        ("todo", {"title": "x", "due": "下周"}),
        ("event", {"title": "x", "start": "2026-12-21", "kind": "party"}),
        ("goal_progress", {"goal_id": str(BOT), "delta": 0.1}),
        ("goal_progress", {"goal_id": str(BOT), "milestone_id": str(BOT), "delta": 3}),
        ("memory", {"text": "x", "kind": "secret"}),
    ):
        with pytest.raises(InvalidCapture):
            normalize(kind, bad)  # type: ignore[arg-type]


async def test_failed_write_releases_the_claim() -> None:
    box = inbox()
    missing_goal = {"title": "x", "goal_id": str(UUID(int=1))}
    sent = await box.submit(ME, draft(box, proposal=missing_goal))
    assert sent.capture is not None
    with pytest.raises(PlannerNotFound):
        await box.accept(ME, sent.capture.id, 1)
    again = await box.captures.get_capture(ME, sent.capture.id, NOW)
    assert again.state == "pending" and again.result is None
    with pytest.raises(PlannerNotFound):
        await box.accept(
            ME, again.id, again.version, proposal={**missing_goal, "title": "拒绝的修改"}
        )
    again = await box.captures.get_capture(ME, sent.capture.id, NOW)
    assert again.state == "pending" and again.proposal == sent.capture.proposal
    done = await box.accept(ME, again.id, again.version, proposal={"title": "x"})
    assert done.capture.state == "edited"


async def test_goal_progress_memory_and_undo() -> None:
    box = inbox()
    goal = await box.planner.save_goal(ME, Goal(box.new_id(), "秋招", due=date(2027, 9, 30)), NOW)
    stone = await box.planner.save_milestone(
        ME, Milestone(box.new_id(), goal.id, "投稿", progress=0.5)
    )
    result = await box.planner.save_key_result(
        ME, KeyResult(box.new_id(), goal.id, "刷题", Decimal(10), Decimal(200), "题")
    )
    sent = await box.submit(
        ME,
        draft(
            box,
            "goal_progress",
            {"goal_id": str(goal.id), "milestone_id": str(stone.id), "delta": 0.2, "note": "初稿"},
        ),
    )
    assert sent.capture is not None
    done = await box.accept(ME, sent.capture.id, 1)
    (saved,) = (await box.planner.goals(ME))[0].milestones
    assert saved.progress == pytest.approx(0.7)
    undone = await box.undo(ME, sent.capture.id, done.capture.version)
    assert undone.state == "dismissed" and undone.result and undone.result["undone"] is True
    (reverted,) = (await box.planner.goals(ME))[0].milestones
    assert reverted.progress == pytest.approx(0.5)
    # Key results count up and never below zero.
    counted = await box.submit(
        ME,
        draft(
            box,
            "goal_progress",
            {"goal_id": str(goal.id), "key_result_id": str(result.id), "delta": 5},
            text="又刷了 5 题",
        ),
    )
    assert counted.capture is not None
    await box.accept(ME, counted.capture.id, 1)
    assert (await box.planner.goals(ME))[0].key_results[0].current == Decimal(15)
    # Memory is written to the user's root scope, only after the user accepts.
    remembered = await box.submit(
        ME, draft(box, "memory", {"text": "拿到校一等奖学金（2026.11）"}, text="奖学金")
    )
    assert remembered.capture is not None
    kept = await box.accept(ME, remembered.capture.id, 1)
    assert kept.capture.result and kept.capture.result["kind"] == "memory"
    assert box.memory is not None
    item = await box.memory.get(ME, UUID(str(kept.capture.result["id"])))
    assert item is not None and item.scope_id == f"user:{ME.user_id}"
    # A proposal naming another account's scope is refused, and the capture stays pending.
    foreign = {"text": "x", "scope_id": f"user:{THEM.user_id}"}
    stray = await box.submit(ME, draft(box, "memory", foreign, text="越界"))
    assert stray.capture is not None
    with pytest.raises(InvalidCapture):
        await box.accept(ME, stray.capture.id, 1)
    assert (await box.captures.get_capture(ME, stray.capture.id, NOW)).state == "pending"


@pytest.mark.parametrize("action", ["auto_accept", "ignore"])
async def test_removed_daily_member_cannot_be_reenabled_or_trigger_a_saved_rule(
    action: RuleAction,
) -> None:
    roster = {BOT}
    box = inbox(roster=roster)
    rule = RouteRule(box.new_id(), RuleMatch(kind="todo", bot_id=BOT), action)
    with pytest.raises(CaptureNotFound):
        await box.save_rule(THEM, rule)
    saved = await box.save_rule(ME, rule)
    roster.clear()
    capture = draft(box)
    assert (await box.submit(ME, capture)).outcome == "pending"
    assert await box.planner.todos(ME) == []
    with pytest.raises(CaptureNotFound):
        await box.dismiss(ME, capture.id, 1, ignore_similar=True)
    off = await box.save_rule(ME, replace(saved, enabled=False), expected=1, disable_only=True)
    with pytest.raises(CaptureNotFound):
        await box.save_rule(ME, replace(off, enabled=True), expected=off.version)
    assert (await box.dismiss(ME, capture.id, 1)).state == "dismissed"


async def test_rules_ignore_auto_accept_and_builtins() -> None:
    other = UUID(int=0x5400_0098)
    box = inbox(roster={BOT, other})
    await box.rules(ME)
    await box.captures.save_rule(
        ME, RouteRule(box.new_id(), RuleMatch(kind="todo", bot_id=BOT), "auto_accept"), NOW
    )
    auto = await box.submit(ME, draft(box))
    assert auto.outcome == "accepted" and auto.capture is not None
    assert auto.capture.decided_by == "rule" and len(await box.planner.todos(ME)) == 1
    # Untrusted captures never skip the user, whatever the rule says.
    risky = await box.submit(ME, draft(box, text="邮件里说要交钱", trust="untrusted"))
    assert risky.outcome == "pending"
    # "记一下" from the user's own conversation: the built-in rule accepts even an event...
    noted = await box.submit(
        ME,
        draft(
            box, "event", {"title": "体检", "start": "2026-12-28T09:00"}, text="体检", explicit=True
        ),
    )
    assert noted.outcome == "accepted"
    # ...unless the user switched it off.
    builtin = next(r for r in await box.rules(ME) if r.builtin == "explicit_note")
    await box.captures.save_rule(ME, replace(builtin, enabled=False), NOW, expected=builtin.version)
    held = await box.submit(
        ME,
        draft(
            box, "event", {"title": "牙医", "start": "2026-12-29T09:00"}, text="牙医", explicit=True
        ),
    )
    assert held.outcome == "pending"
    # Dismissing with "ignore similar" adds an ignore rule; the next one is dropped.
    first = await box.submit(ME, draft(box, "memory", {"text": "喜欢猫"}, text="猫", bot=other))
    assert first.capture is not None
    await box.dismiss(ME, first.capture.id, 1, ignore_similar=True)
    dropped = await box.submit(ME, draft(box, "memory", {"text": "喜欢狗"}, text="狗", bot=other))
    assert dropped.outcome == "ignored" and dropped.capture is None


async def test_three_accepts_in_a_row_suggest_a_rule() -> None:
    box = inbox()
    suggestions = []
    for n in range(3):
        sent = await box.submit(ME, draft(box, text=f"待办 {n}"))
        assert sent.capture is not None
        suggestions.append((await box.accept(ME, sent.capture.id, 1)).suggest_rule)
    assert suggestions == [False, False, True]


async def test_other_accounts_cannot_touch_captures() -> None:
    box = inbox()
    sent = await box.submit(ME, draft(box))
    assert sent.capture is not None
    for attempt in (
        box.accept(THEM, sent.capture.id, 1),
        box.dismiss(THEM, sent.capture.id, 1),
        box.undo(THEM, sent.capture.id, 1),
    ):
        with pytest.raises(CaptureNotFound):
            await attempt
    assert await box.captures.captures(THEM, NOW) == []


def test_normalize_keeps_only_known_fields() -> None:
    clean: JsonObject = normalize("todo", {"title": " 买牛奶 ", "evil": 1})
    assert clean == {"title": "买牛奶", "priority": 2}
