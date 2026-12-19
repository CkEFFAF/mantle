"""iCalendar (RFC 5545) export and import for the daily planner (m34 §3.2, D-06).

Export writes events with their reminders as VALARMs, and to-dos with a deadline as events
(most phone calendars ignore VTODO). Import reads VEVENTs: summary, start, end, location, UID;
recurring events come in as their first occurrence and are counted as such.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mantle.substrate.daily_protocol import Event, Todo

PRODID = "-//Mantle//Daily planner//ZH"
MAX_IMPORT_EVENTS = 2000


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line after a space."""
    out, current = [], b""
    for char in line:
        piece = char.encode()
        if len(current) + len(piece) > 75:
            out.append(current.decode())
            current = b" " + piece
        else:
            current += piece
    out.append(current.decode())
    return "\r\n".join(out)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def build(
    events: Iterable[Event], todos: Iterable[Todo], *, name: str, now: datetime, zone: str
) -> str:
    tz = ZoneInfo(zone)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(name)}",
        f"X-WR-TIMEZONE:{zone}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
    ]
    for event in events:
        lines += ["BEGIN:VEVENT", f"UID:{event.id}@mantle", f"DTSTAMP:{_stamp(now)}"]
        if event.all_day:
            day = event.starts_at.astimezone(tz).date()
            last = event.ends_at.astimezone(tz).date() if event.ends_at else day
            lines += [
                f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
                f"DTEND;VALUE=DATE:{last + timedelta(days=1):%Y%m%d}",
            ]
        else:
            end = event.ends_at or event.starts_at + timedelta(hours=1)
            lines += [f"DTSTART:{_stamp(event.starts_at)}", f"DTEND:{_stamp(end)}"]
        lines.append(f"SUMMARY:{_escape(event.title)}")
        if event.location:
            lines.append(f"LOCATION:{_escape(event.location)}")
        for minutes in event.remind_minutes:
            lines += [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape(event.title)}",
                f"TRIGGER:-PT{minutes}M",
                "END:VALARM",
            ]
        lines.append("END:VEVENT")
    for todo in todos:
        if todo.due_at is None or todo.state != "open":
            continue
        lines += ["BEGIN:VEVENT", f"UID:todo-{todo.id}@mantle", f"DTSTAMP:{_stamp(now)}"]
        if todo.due_kind == "date":
            day = todo.due_at.astimezone(tz).date()
            lines += [
                f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
                f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}",
            ]
        else:
            lines += [
                f"DTSTART:{_stamp(todo.due_at)}",
                f"DTEND:{_stamp(todo.due_at + timedelta(minutes=15))}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape(todo.title)}",
                "TRIGGER:-PT30M",
                "END:VALARM",
            ]
        lines += [f"SUMMARY:{_escape('待办：' + todo.title)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


@dataclass(frozen=True, slots=True)
class Imported:
    uid: str
    title: str
    starts_at: datetime
    ends_at: datetime | None
    all_day: bool
    location: str | None
    recurring: bool


class InvalidCalendar(ValueError):
    """The upload is not an iCalendar file we can read."""


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _unescape(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _when(params: dict[str, str], value: str, zone: ZoneInfo) -> tuple[datetime, bool]:
    value = value.strip()
    if params.get("VALUE") == "DATE" or len(value) == 8:
        day = date(int(value[:4]), int(value[4:6]), int(value[6:8]))
        return datetime.combine(day, time(0), zone), True
    moment = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return moment.replace(tzinfo=UTC), False
    tzid = params.get("TZID")
    try:
        return moment.replace(tzinfo=ZoneInfo(tzid) if tzid else zone), False
    except (ZoneInfoNotFoundError, ValueError):
        return moment.replace(tzinfo=zone), False


def parse(text: str, zone: str) -> list[Imported]:
    tz = ZoneInfo(zone)
    lines = _unfold(text)
    if not lines or lines[0].strip().upper() != "BEGIN:VCALENDAR":
        raise InvalidCalendar
    found: list[Imported] = []
    current: dict[str, tuple[dict[str, str], str]] | None = None
    depth = 0
    for line in lines:
        name_part, sep, value = line.partition(":")
        if not sep:
            continue
        name, *raw_params = name_part.split(";")
        name = name.upper()
        params = {k.upper(): v.strip('"') for k, _, v in (p.partition("=") for p in raw_params)}
        if name == "BEGIN" and value.upper() == "VEVENT":
            current, depth = {}, 0
        elif current is not None and name == "BEGIN":
            depth += 1  # VALARM and friends: their fields are not the event's
        elif current is not None and name == "END" and value.upper() != "VEVENT":
            depth -= 1
        elif current is not None and name == "END":
            if "DTSTART" in current and "SUMMARY" in current:
                try:
                    start, all_day = _when(*current["DTSTART"], tz)
                    end = _when(*current["DTEND"], tz)[0] if "DTEND" in current else None
                except (ValueError, IndexError):
                    current = None
                    continue
                if all_day and end is not None:
                    end -= timedelta(days=1)  # DTEND of a date is exclusive
                if end is not None and end < start:
                    end = None
                found.append(
                    Imported(
                        current.get("UID", ({}, ""))[1][:200],
                        _unescape(current["SUMMARY"][1]).strip()[:200] or "（无标题）",
                        start,
                        end,
                        all_day,
                        (_unescape(current["LOCATION"][1]).strip()[:200] or None)
                        if "LOCATION" in current
                        else None,
                        "RRULE" in current,
                    )
                )
                if len(found) > MAX_IMPORT_EVENTS:
                    raise InvalidCalendar
            current = None
        elif current is not None and depth == 0:
            current[name] = (params, value)
    return found
