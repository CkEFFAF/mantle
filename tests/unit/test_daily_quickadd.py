from datetime import UTC, datetime

import pytest

from mantle.daily.quickadd import parse

# Friday 2026-12-18 10:00 in Shanghai.
NOW = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)


def local(parsed_time: datetime | None) -> str:
    assert parsed_time is not None
    return parsed_time.strftime("%m-%d %H:%M")


@pytest.mark.parametrize(
    ("text", "kind", "when", "title"),
    [
        ("下午 3 点提醒我交台账", "event", "12-18 15:00", "交台账"),
        ("明天 9:30 组会", "event", "12-19 09:30", "组会"),
        ("下周二下午两点论文讨论", "event", "12-22 14:00", "论文讨论"),
        ("晚上八点半健身", "event", "12-18 20:30", "健身"),
        ("今晚 7 点和家人吃饭", "event", "12-18 19:00", "和家人吃饭"),
        ("12月24日 18:00 平安夜聚餐", "event", "12-24 18:00", "平安夜聚餐"),
    ],
)
def test_times_become_events(text: str, kind: str, when: str, title: str) -> None:
    got = parse(text, NOW)
    assert got.kind == kind
    assert local(got.starts_at) == when
    assert got.title == title


def test_reminder_keyword_marks_the_event_as_a_reminder() -> None:
    assert parse("下午 3 点提醒我交台账", NOW).event_kind == "remind"
    assert parse("明天 9:30 组会", NOW).event_kind == "meet"


@pytest.mark.parametrize(
    ("text", "due", "due_kind", "title"),
    [
        ("周五前写完周报", "12-18 23:59", "date", "写完周报"),
        ("下周一前交奖学金材料", "12-21 23:59", "date", "交奖学金材料"),
        ("3天后续费域名", "12-21 23:59", "date", "续费域名"),
        ("明天下午 5 点前回复师兄", "12-19 17:00", "datetime", "回复师兄"),
        ("12/31 年度复盘", "12-31 23:59", "date", "年度复盘"),
    ],
)
def test_dates_and_deadlines_become_todos(text: str, due: str, due_kind: str, title: str) -> None:
    got = parse(text, NOW)
    assert got.kind == "todo"
    assert local(got.due_at) == due
    assert got.due_kind == due_kind
    assert got.title == title


def test_text_without_time_is_a_plain_todo() -> None:
    got = parse("买洗衣液、牛奶", NOW)
    assert got.kind == "todo" and got.due_at is None and got.due_kind == "none"
    assert got.title == "买洗衣液、牛奶"


def test_earlier_time_today_without_a_day_moves_to_tomorrow() -> None:
    got = parse("8 点晨跑", NOW)
    assert local(got.starts_at) == "12-19 08:00"
