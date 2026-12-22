"""One sentence → a schedule for a dedicated bot; built-in routine templates (D-07, D-08)."""

import pytest

from mantle.automation.schedule import calendar
from mantle.daily.routines import TEMPLATES, Supervision, UnclearSchedule, parse, preview_steps


@pytest.mark.parametrize("mode", ["auto", "confirm", "step"])
def test_dry_run_stops_before_delivery(mode: Supervision) -> None:
    plan = preview_steps(mode)
    assert plan == preview_steps(mode)
    assert [s.action for s in plan[:3]] == ["schedule", "collect", "generate"]
    assert [s.action for s in plan[3:]] == (["send"] if mode == "auto" else ["confirm", "send"])
    assert [s.action for s in plan if s.stop_before] == ["send" if mode == "auto" else "confirm"]
    assert all(s.expected_input and s.expected_output for s in plan)


@pytest.mark.parametrize(
    ("text", "cron", "bot", "when"),
    [
        ("每周五下午4点半把本周工作填进台账", "30 16 * * 5", "clerk", "每周五 16:30"),
        ("每天早上8点给我AI热点", "0 8 * * *", "news-scout", "每天 08:00"),
        ("每天晚上九点提醒我写日记", "0 21 * * *", "scheduler", "每天 21:00"),
        ("每月1号整理上个月的记账", "0 9 1 * *", "archivist", "每月 1 号 09:00"),
        ("工作日上午10点15分看一下待办", "15 10 * * 1-5", "scheduler", "工作日 10:15"),
        ("周末中午12点提醒我买菜", "0 12 * * 0,6", "life-assistant", "周末 12:00"),
        ("每星期日晚上8点 回顾这周", "0 20 * * 0", "scheduler", "每周日 20:00"),
    ],
)
def test_sentences_become_schedules(text: str, cron: str, bot: str, when: str) -> None:
    draft = parse(text)
    assert (draft.cron, draft.bot_slug, draft.when) == (cron, bot, when)
    calendar(draft.cron, "Asia/Shanghai")  # the M5 scheduler accepts it
    assert draft.instructions and len(draft.name) <= 20


def test_the_task_text_drops_the_schedule() -> None:
    assert parse("每周五下午4点半把本周工作填进台账").instructions == "把本周工作填进台账"


@pytest.mark.parametrize("text", ["帮我整理一下", "每月35号对账", "x"])
def test_unclear_sentences_are_refused(text: str) -> None:
    with pytest.raises(UnclearSchedule):
        parse(text)


def test_templates_have_valid_schedules_and_known_bots() -> None:
    assert len({t.key for t in TEMPLATES}) == len(TEMPLATES)
    for t in TEMPLATES:
        calendar(t.cron, "UTC")
        assert t.bot_slug in {"scheduler", "life-assistant", "clerk", "news-scout", "archivist"}


async def test_read_tools_show_the_day_in_the_users_zone() -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from typing import Any, cast
    from uuid import UUID

    from mantle.core.tenancy import TenantContext
    from mantle.runtime.daily_tools import build_daily_tools
    from mantle.runtime.tools import ToolContext
    from mantle.substrate.captures_fakes import InMemoryCaptureStore
    from mantle.substrate.captures_protocol import Capture
    from mantle.substrate.daily_fakes import InMemoryPlannerStore
    from mantle.substrate.daily_protocol import Event, Todo

    me, them = TenantContext(UUID(int=5701)), TenantContext(UUID(int=5702))
    now = datetime(2026, 12, 19, 1, tzinfo=UTC)  # 09:00 in Shanghai
    planner, captures = InMemoryPlannerStore(), InMemoryCaptureStore()
    await planner.save_event(
        me, Event(UUID(int=1), "组会", now + timedelta(hours=6), location="三楼"), now
    )
    await planner.save_todo(
        me, Todo(UUID(int=2), "交台账", now + timedelta(hours=8), "datetime"), now
    )
    await planner.save_todo(me, Todo(UUID(int=3), "过期的", now - timedelta(days=2), "date"), now)
    await captures.add_capture(
        me, Capture(UUID(int=4), "todo", "回邮件", {"title": "回邮件"}, dedupe_key="k"), now
    )

    async def zone_of(ctx: TenantContext) -> str:
        return "Asia/Shanghai"

    async def submit(ctx: TenantContext, draft: Capture) -> tuple[str, UUID | None]:
        return "pending", None

    tools = {
        t.name: t
        for t in build_daily_tools(
            submit=submit,
            ids=lambda: UUID(int=9),
            planner=planner,
            captures=captures,
            zone_of=zone_of,
            now=lambda: now,
        )
    }
    assert {"daily.calendar.list", "daily.todos.list", "daily.inbox.list"} <= set(tools)
    assert all(
        tools[n].action_class == "read"
        for n in ("daily.calendar.list", "daily.todos.list", "daily.inbox.list")
    )

    def call(ctx: TenantContext) -> ToolContext:
        bot = SimpleNamespace(id=UUID(int=8), name="日程助手", scope_id="x", projects=[])
        return ToolContext(
            ctx, cast(Any, bot), cast(Any, SimpleNamespace(conversation_id=None)), cast(Any, None)
        )

    day = (await tools["daily.calendar.list"].handler(call(me), {})).content
    assert (
        "12-19 15:00 组会 @三楼" in day
        and "待办截止 12-19 17:00 交台账" in day
        and "Asia/Shanghai" in day
    )
    listed = (await tools["daily.todos.list"].handler(call(me), {})).content
    assert "[逾期] 过期的" in listed and "交台账" in listed
    assert "回邮件" in (await tools["daily.inbox.list"].handler(call(me), {})).content
    # Another account's bot sees nothing of it.
    assert "没有安排" in (await tools["daily.calendar.list"].handler(call(them), {})).content
    assert (await tools["daily.todos.list"].handler(call(them), {})).content == "没有待办。"
    assert (await tools["daily.inbox.list"].handler(call(them), {})).content == "收件箱是空的。"
