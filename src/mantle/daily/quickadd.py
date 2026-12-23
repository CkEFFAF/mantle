"""Deterministic parsing of one-line Chinese planner input (0010 DS-1-5, DS-5-1).

「下午 3 点提醒我交台账」→ a reminder today at 15:00; 「周五前写完周报」→ a to-do due Friday;
「明天 9:30 组会」→ an event tomorrow 09:30; anything without a recognisable time → a plain to-do.
No model is involved; text the parser cannot place stays a to-do without a date.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

_DAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_NUM = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_RELATIVE = re.compile(r"(大后天|后天|明天|明早|明晚|今天|今晚|今早)")
_WEEKDAY = re.compile(r"(下下|下|这|本)?(?:周|星期|礼拜)([一二三四五六日天])")
_MONTH_DAY = re.compile(r"(?:(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?|(\d{1,2})[/-](\d{1,2})(?![\d:]))")
_IN_DAYS = re.compile(r"(\d+|[一二两三四五六七八九十]+)\s*天后")
_CLOCK = re.compile(r"(\d{1,2})[:：](\d{2})")
_HOUR = re.compile(
    r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*(\d{1,2}|[一二两三四五六七八九十]+)\s*点\s*(半|(\d{1,2})\s*分?)?"
)
_PERIOD = re.compile(r"(凌晨|早上|上午|中午|下午|傍晚|晚上)")
_BEFORE = re.compile(r"(之前|以前|前)(?=\s|$|[，,。；;]|[一-鿿])")
_REMIND = re.compile(r"(提醒我|提醒一下|叫我|记得)")
_FILLER = re.compile(r"^[\s，,。、:：要把去]+|[\s，,。、]+$")


@dataclass(frozen=True, slots=True)
class Parsed:
    kind: Literal["event", "todo"]
    title: str
    starts_at: datetime | None = None  # events
    due_at: datetime | None = None  # to-dos
    due_kind: Literal["none", "date", "datetime"] = "none"
    event_kind: Literal["meet", "remind", "deadline"] = "meet"


def _number(text: str) -> int:
    if text.isdigit():
        return int(text)
    if text.startswith("十"):
        return 10 + (_NUM.get(text[1:], 0) if len(text) > 1 else 0)
    if "十" in text:
        tens, _, ones = text.partition("十")
        return _NUM.get(tens, 1) * 10 + (_NUM.get(ones, 0) if ones else 0)
    return _NUM.get(text, 0)


def _cut(text: str, match: re.Match[str]) -> str:
    return (text[: match.start()] + " " + text[match.end() :]).strip()


def parse(text: str, now: datetime, zone: str = "Asia/Shanghai") -> Parsed:
    tz = ZoneInfo(zone)
    local = now.astimezone(tz)
    rest = " ".join(text.split())
    day: date | None = None
    period: str | None = None

    if m := _RELATIVE.search(rest):
        word = m.group(1)
        offset = {
            "今天": 0,
            "今晚": 0,
            "今早": 0,
            "明天": 1,
            "明早": 1,
            "明晚": 1,
            "后天": 2,
            "大后天": 3,
        }[word]
        day = local.date() + timedelta(days=offset)
        period = {"今晚": "晚上", "明晚": "晚上", "今早": "早上", "明早": "早上"}.get(word)
        rest = _cut(rest, m)
    elif m := _IN_DAYS.search(rest):
        day = local.date() + timedelta(days=_number(m.group(1)))
        rest = _cut(rest, m)
    elif m := _WEEKDAY.search(rest):
        target = _DAYS[m.group(2)]
        base = local.date() - timedelta(days=local.weekday())
        weeks = {"下": 1, "下下": 2}.get(m.group(1) or "", 0)
        day = base + timedelta(days=target + 7 * weeks)
        if weeks == 0 and day < local.date():
            day += timedelta(days=7)
        rest = _cut(rest, m)
    elif m := _MONTH_DAY.search(rest):
        month = int(m.group(1) or m.group(3))
        dom = int(m.group(2) or m.group(4))
        try:
            day = date(local.year, month, dom)
            if day < local.date() - timedelta(days=60):
                day = date(local.year + 1, month, dom)
        except ValueError:
            day = None
        rest = _cut(rest, m) if day else rest

    at: time | None = None
    if m := _CLOCK.search(rest):
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour < 24 and minute < 60:
            p = _PERIOD.search(rest[: m.start()])
            if p and p.group(1) in ("下午", "傍晚", "晚上") and hour < 12:
                hour += 12
            at = time(hour, minute)
            rest = _cut(rest, m)
            if p:
                rest = rest.replace(p.group(1), " ", 1)
    elif m := _HOUR.search(rest):
        hour = _number(m.group(2))
        minute = 30 if m.group(3) == "半" else int(m.group(4) or 0)
        word = m.group(1) or period
        if word in ("下午", "傍晚", "晚上") and hour < 12:
            hour += 12
        if word == "中午" and hour < 6:
            hour += 12
        if hour < 24 and minute < 60:
            at = time(hour, minute)
            rest = _cut(rest, m)

    before = _BEFORE.search(rest)
    if before:
        rest = _cut(rest, before)
    remind = _REMIND.search(rest)
    if remind:
        rest = _cut(rest, remind)
    title = _FILLER.sub("", " ".join(rest.split())) or text.strip()[:200]
    title = title[:200]

    if at is not None:
        when = datetime.combine(day or local.date(), at, tz)
        if day is None and when < local:
            when += timedelta(days=1)
        if before:
            return Parsed("todo", title, due_at=when, due_kind="datetime")
        return Parsed("event", title, starts_at=when, event_kind="remind" if remind else "meet")
    if day is not None:
        due = datetime.combine(day, time(23, 59), tz)
        return Parsed("todo", title, due_at=due, due_kind="date")
    return Parsed("todo", title)
