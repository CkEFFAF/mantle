from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.daily.service import Planner, goal_progress
from mantle.substrate.daily_fakes import InMemoryPlannerStore
from mantle.substrate.daily_protocol import (
    Event,
    Goal,
    Milestone,
    PlannerConflict,
    PlannerNotFound,
    Todo,
)

ME = TenantContext(UUID(int=5301))
THEM = TenantContext(UUID(int=5302))
NOW = datetime(2026, 12, 18, 2, tzinfo=UTC)  # 10:00 in Shanghai
TZ = "Asia/Shanghai"


def planner() -> Planner:
    counter = iter(range(1, 10_000))
    return Planner(
        InMemoryPlannerStore(), lambda: UUID(int=0x5300_0000 + next(counter)), lambda: NOW
    )


async def test_overview_counts_today_in_the_users_time_zone() -> None:
    p = planner()
    await p.store.save_event(ME, Event(p.new_id(), "早会", NOW - timedelta(hours=1)), NOW)
    soon = await p.store.save_event(ME, Event(p.new_id(), "组会", NOW + timedelta(hours=4)), NOW)
    await p.store.save_event(ME, Event(p.new_id(), "明天", NOW + timedelta(days=1)), NOW)
    await p.store.save_todo(
        ME, Todo(p.new_id(), "今天交", NOW + timedelta(hours=6), "datetime"), NOW
    )
    await p.store.save_todo(ME, Todo(p.new_id(), "过期", NOW - timedelta(days=2), "date"), NOW)
    await p.store.save_todo(ME, Todo(p.new_id(), "没日期"), NOW)
    view = await p.overview(ME, TZ)
    assert view.day == date(2026, 12, 18)
    assert (view.events_today, view.todos_today, view.overdue, view.open_todos) == (2, 1, 1, 3)
    assert view.next_event is not None and view.next_event.id == soon.id
    empty = await p.overview(THEM, TZ)
    assert (empty.events_today, empty.open_todos, empty.next_event) == (0, 0, None)


async def test_quick_add_creates_events_or_todos() -> None:
    p = planner()
    reminder = await p.quick_add(ME, "下午 3 点提醒我交台账", TZ)
    assert (
        isinstance(reminder, Event)
        and reminder.kind == "remind"
        and reminder.remind_minutes == (0,)
    )
    assert reminder.source.kind == "quick_add" and reminder.title == "交台账"
    todo = await p.quick_add(ME, "周五前写完周报", TZ)
    assert isinstance(todo, Todo) and todo.due_kind == "date"
    plain = await p.quick_add(ME, "买洗衣液", TZ)
    assert isinstance(plain, Todo) and plain.due_at is None


async def test_complete_and_reopen_track_versions() -> None:
    p = planner()
    todo = await p.store.save_todo(ME, Todo(p.new_id(), "写周报"), NOW)
    done = await p.complete(ME, todo.id, True, 1)
    assert done.state == "done" and done.done_at == NOW and done.version == 2
    with pytest.raises(PlannerConflict):
        await p.complete(ME, todo.id, False, 1)
    with pytest.raises(PlannerNotFound):
        await p.complete(THEM, todo.id, True, 2)
    reopened = await p.complete(ME, todo.id, False, 2)
    assert reopened.state == "open" and reopened.done_at is None


def test_goal_progress_averages_live_milestones() -> None:
    goal = Goal(UUID(int=1), "目标")
    stones = (
        Milestone(UUID(int=2), goal.id, "a", state="done"),
        Milestone(UUID(int=3), goal.id, "b", progress=0.5),
        Milestone(UUID(int=4), goal.id, "c", state="dropped", progress=0.0),
    )
    assert goal_progress(goal) == 0.0
    assert goal_progress(Goal(goal.id, "目标", milestones=stones)) == 0.75
    assert goal_progress(Goal(goal.id, "目标", state="done")) == 1.0
