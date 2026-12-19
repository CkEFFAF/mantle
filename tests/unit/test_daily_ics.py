"""ICS export round-trips through import; reminders become VALARMs (D-06)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.daily.ics import InvalidCalendar, build, parse
from mantle.substrate.daily_protocol import Event, Todo

NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)


def test_export_has_events_alarms_and_due_todos() -> None:
    events = [
        Event(
            UUID(int=1),
            "组会, 三楼; 带电脑",
            NOW,
            NOW + timedelta(hours=1),
            location="实验楼 301",
            remind_minutes=(10, 60),
        ),
        Event(UUID(int=2), "元旦", datetime(2026, 12, 31, 16, tzinfo=UTC), all_day=True),
    ]
    todos = [
        Todo(UUID(int=3), "交台账", NOW + timedelta(hours=6), "datetime"),
        Todo(UUID(int=4), "写周报", datetime(2026, 12, 25, 15, 59, tzinfo=UTC), "date"),
        Todo(UUID(int=5), "没日期"),
        Todo(UUID(int=6), "做完了", NOW, "datetime", state="done"),
    ]
    text = build(events, todos, name="Mantle 日程", now=NOW, zone="Asia/Shanghai")
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    assert (
        "SUMMARY:组会\\, 三楼\; 带电脑" in text
        and "TRIGGER:-PT10M" in text
        and "TRIGGER:-PT60M" in text
    )
    assert "DTSTART;VALUE=DATE:20270101" in text  # 16:00 UTC is Jan 1 in Shanghai
    assert "待办：交台账" in text and "待办：写周报" in text
    assert "没日期" not in text and "做完了" not in text
    back = parse(text, "Asia/Shanghai")
    titles = {i.title: i for i in back}
    assert (
        titles["组会, 三楼; 带电脑"].starts_at == NOW
        and titles["组会, 三楼; 带电脑"].location == "实验楼 301"
    )
    assert titles["元旦"].all_day and titles["元旦"].ends_at == titles["元旦"].starts_at


def test_import_reads_zones_dates_and_recurrence() -> None:
    text = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "BEGIN:VEVENT",
            "UID:a1",
            "SUMMARY:周会",
            "DTSTART;TZID=America/New_York:20261221T090000",
            "DTEND;TZID=America/New_York:20261221T100000",
            "RRULE:FREQ=WEEKLY",
            "BEGIN:VALARM",
            "TRIGGER:-PT5M",
            "SUMMARY:不是事件标题",
            "END:VALARM",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:a2",
            "SUMMARY:很长的标题",
            " 续行",
            "DTSTART:20261222T010000Z",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "SUMMARY:没有开始时间",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    weekly, long = parse(text, "Asia/Shanghai")
    assert weekly.title == "周会" and weekly.recurring and weekly.uid == "a1"
    assert weekly.starts_at.astimezone(UTC) == datetime(2026, 12, 21, 14, tzinfo=UTC)
    assert long.title == "很长的标题续行" and long.starts_at == datetime(
        2026, 12, 22, 1, tzinfo=UTC
    )


def test_import_refuses_non_calendars() -> None:
    with pytest.raises(InvalidCalendar):
        parse("hello", "UTC")
