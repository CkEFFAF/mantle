"""Planner store contract: the same cases against the fake and PostgreSQL (0053)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.daily import PostgresPlannerStore
from mantle.substrate.daily_fakes import InMemoryPlannerStore
from mantle.substrate.daily_protocol import (
    Event,
    Goal,
    InvalidPlannerValue,
    KeyResult,
    Milestone,
    PlannerConflict,
    PlannerNotFound,
    PlannerStore,
    Source,
    Todo,
)
from mantle.substrate.database import Database

ME = TenantContext(OWNER)
THEM = TenantContext(STRANGER)
NOW = datetime(2026, 12, 18, 2, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 53_000 + n)


@pytest.fixture
async def planner_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.daily_day_marks WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_goal_checkins WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_key_results WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_milestones WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_todos WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_goals WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_events WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def planner(request: pytest.FixtureRequest) -> PlannerStore:
    if request.param == "postgres":
        return PostgresPlannerStore(request.getfixturevalue("planner_db"))
    return InMemoryPlannerStore()


async def test_events_range_versions_and_isolation(planner: PlannerStore) -> None:
    event = Event(
        uid(1),
        "组会",
        NOW,
        NOW + timedelta(hours=1),
        kind="meet",
        remind_minutes=(10,),
        source=Source("bot", uid(99), "日程助手"),
    )
    made = await planner.save_event(ME, event, NOW)
    assert made.version == 1 and made.source.bot_id == uid(99)
    assert [
        e.id
        for e in await planner.events_between(
            ME, NOW - timedelta(hours=2), NOW + timedelta(hours=2)
        )
    ] == [uid(1)]
    assert (
        await planner.events_between(ME, NOW + timedelta(hours=2), NOW + timedelta(hours=3)) == []
    )
    moved = await planner.save_event(ME, replace(made, title="组会（改到三楼）"), NOW, expected=1)
    assert moved.version == 2 and moved.title == "组会（改到三楼）"
    with pytest.raises(PlannerConflict) as stale:
        await planner.save_event(ME, replace(made, title="旧"), NOW, expected=1)
    assert stale.value.current == 2
    # Another account sees nothing and cannot change or delete the row.
    assert (
        await planner.events_between(THEM, NOW - timedelta(days=1), NOW + timedelta(days=1)) == []
    )
    with pytest.raises(PlannerNotFound):
        await planner.get_event(THEM, uid(1))
    with pytest.raises(PlannerNotFound):
        await planner.save_event(THEM, replace(made, title="x"), NOW, expected=2)
    with pytest.raises(PlannerNotFound):
        await planner.delete_event(THEM, uid(1))
    await planner.delete_event(ME, uid(1))
    with pytest.raises(PlannerNotFound):
        await planner.get_event(ME, uid(1))


async def test_event_validation(planner: PlannerStore) -> None:
    with pytest.raises(InvalidPlannerValue):
        await planner.save_event(ME, Event(uid(2), "倒着", NOW, NOW - timedelta(minutes=1)), NOW)
    with pytest.raises(InvalidPlannerValue):
        await planner.save_event(ME, Event(uid(3), " ", NOW), NOW)


async def test_todos_goals_and_cascades(planner: PlannerStore) -> None:
    goal = await planner.save_goal(
        ME, Goal(uid(10), "秋招拿到 offer", "想做研究", date(2027, 9, 30)), NOW
    )
    stone = await planner.save_milestone(
        ME, Milestone(uid(11), goal.id, "投稿", date(2027, 1, 4), "run", 0.7)
    )
    result = await planner.save_key_result(
        ME, KeyResult(uid(12), goal.id, "刷题", Decimal(86), Decimal(200), "题")
    )
    todo = await planner.save_todo(
        ME, Todo(uid(13), "写周报", NOW + timedelta(hours=8), "datetime", 1, goal.id), NOW
    )
    plain = await planner.save_todo(ME, Todo(uid(14), "买牛奶"), NOW)
    goals = await planner.goals(ME)
    assert [g.id for g in goals] == [goal.id]
    assert goals[0].milestones == (stone,) and goals[0].key_results == (result,)
    assert [t.id for t in await planner.todos(ME)] == [todo.id, plain.id]
    assert [t.id for t in await planner.todos(ME, due_before=NOW + timedelta(days=1))] == [todo.id]
    done = await planner.save_todo(ME, replace(plain, state="done", done_at=NOW), NOW, expected=1)
    assert [t.id for t in await planner.todos(ME)] == [todo.id]
    assert [t.id for t in await planner.todos(ME, states=("done",))] == [done.id]
    # Cross-account: goals, milestones, results and to-dos stay invisible and untouchable.
    assert await planner.goals(THEM) == [] and await planner.todos(THEM) == []
    for attempt in (
        planner.save_todo(THEM, Todo(uid(15), "借用别人的目标", goal_id=goal.id), NOW),
        planner.save_milestone(THEM, Milestone(uid(16), goal.id, "x")),
        planner.save_key_result(THEM, KeyResult(uid(17), goal.id, "x", Decimal(0), Decimal(1))),
        planner.delete_goal(THEM, goal.id),
        planner.delete_milestone(THEM, stone.id),
        planner.delete_key_result(THEM, result.id),
        planner.delete_todo(THEM, todo.id),
        planner.get_todo(THEM, todo.id),
    ):
        with pytest.raises(PlannerNotFound):
            await attempt
    # Deleting a goal removes its milestones and results and detaches its to-dos.
    await planner.delete_goal(ME, goal.id)
    assert await planner.goals(ME) == []
    assert (await planner.get_todo(ME, todo.id)).goal_id is None


async def test_day_marks(planner: PlannerStore) -> None:
    day = date(2026, 12, 24)
    assert (await planner.set_marks(ME, day, ("平安夜", "休息", "平安夜"))).labels == (
        "平安夜",
        "休息",
    )
    assert [
        m.day for m in await planner.marks_between(ME, date(2026, 12, 1), date(2026, 12, 31))
    ] == [day]
    assert await planner.marks_between(THEM, date(2026, 12, 1), date(2026, 12, 31)) == []
    with pytest.raises(InvalidPlannerValue):
        await planner.set_marks(ME, day, ("超过八个字的一个标记",))
    await planner.set_marks(ME, day, ())
    assert await planner.marks_between(ME, date(2026, 12, 1), date(2026, 12, 31)) == []


async def test_concurrent_updates_have_one_winner(planner: PlannerStore) -> None:
    todo = await planner.save_todo(ME, Todo(uid(20), "并发"), NOW)
    outcomes = await asyncio.gather(
        *(
            planner.save_todo(ME, replace(todo, title=f"第{i}个"), NOW, expected=1)
            for i in range(5)
        ),
        return_exceptions=True,
    )
    assert sum(1 for o in outcomes if isinstance(o, Todo)) == 1
    assert all(isinstance(o, (Todo, PlannerConflict)) for o in outcomes)


async def test_weekly_checkins(planner: PlannerStore) -> None:
    monday = date(2026, 12, 14)
    await planner.save_checkin(ME, monday, "第一版", NOW)
    again = await planner.save_checkin(ME, monday, "改过的", NOW + timedelta(hours=1))
    await planner.save_checkin(ME, date(2026, 12, 7), "上周", NOW)
    assert again.text == "改过的"
    assert [(c.week, c.text) for c in await planner.checkins(ME)] == [
        (monday, "改过的"),
        (date(2026, 12, 7), "上周"),
    ]
    assert await planner.checkins(THEM) == []
    with pytest.raises(InvalidPlannerValue):
        await planner.save_checkin(ME, date(2026, 12, 15), "周二不是一周的开始", NOW)
    with pytest.raises(InvalidPlannerValue):
        await planner.save_checkin(ME, monday, " ", NOW)
