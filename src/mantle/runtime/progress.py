"""How far a task is, as its bot reports it: steps, what it is doing now and when it expects to be
done (0021). The report lives under ``report`` in the task's progress, next to the loop's own keys.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, cast

from pydantic import JsonValue

from mantle.core.protocol import JsonObject

type StepState = Literal["todo", "doing", "done"]
MAX_STEPS = 20
MAX_MINUTES = 10_080
REMIND_AFTER = timedelta(minutes=5)
"""How long a run may work without a report before its bot is reminded, and between reminders."""
NOTE = (
    "[Mantle] The user watches your progress and wants to know when this will be done. If the work "
    "takes more than about two minutes, call mantle.tasks.update first with progress.steps and "
    "progress.minutes_left, and again whenever a step ends or the estimate changes. Write the "
    "steps in the user's language."
)
REMINDER = (
    "[Mantle reminder] You have not reported progress for a while and the user is waiting. Call "
    "tasks.update with progress.steps, stage and minutes_left now, then go on with the work."
)
_STATES: dict[object, StepState] = {
    "pending": "todo",
    "in_progress": "doing",
    "completed": "done",
}


@dataclass(frozen=True, slots=True)
class Step:
    title: str
    state: StepState


@dataclass(frozen=True, slots=True)
class Report:
    percent: int | None
    now: str | None
    next: str | None
    steps: tuple[Step, ...]
    due: datetime | None
    at: datetime | None


def reported(progress: JsonObject, given: Mapping[str, JsonValue], now: datetime) -> JsonObject:
    """Merge what a bot said. What it leaves out stays, except where the new steps replace it."""
    report = dict(_mapping(progress.get("report")))
    if "steps" in given:
        report["steps"] = given["steps"]
        report.pop("percent", None)
        report.pop("now", None)
    for name, key in (("percent", "percent"), ("stage", "now"), ("next", "next")):
        if name in given:
            report[key] = given[name]
    minutes = given.get("minutes_left")
    if isinstance(minutes, int):
        report["due"] = (now + timedelta(minutes=minutes)).isoformat()
    report["at"] = now.isoformat()
    return {**progress, "report": report}


def planned(
    progress: JsonObject, titles: Sequence[object], states: Sequence[object], now: datetime
) -> JsonObject | None:
    """A local agent's own plan as steps; ``None`` when it says nothing new."""
    if not titles or len(titles) != len(states):
        return None
    steps: list[JsonValue] = [
        {"title": str(title)[:200], "state": _STATES.get(state, "todo")}
        for title, state in zip(titles[:MAX_STEPS], states, strict=False)
        if str(title).strip()
    ]
    if not steps or steps == _mapping(progress.get("report")).get("steps"):
        return None
    return reported(progress, {"steps": steps}, now)


def reminder_due(
    progress: JsonObject, started: datetime | None, reminded: datetime | None, now: datetime
) -> bool:
    said = _moment(_mapping(progress.get("report")).get("at"))
    last = max((at for at in (started, reminded, said) if at is not None), default=None)
    return last is not None and now - last >= REMIND_AFTER


def report_of(progress: JsonObject) -> Report | None:
    """What to show. Old and foreign shapes are read as far as they make sense."""
    report = _mapping(progress.get("report"))
    steps = tuple(
        Step(str(item["title"]), cast(StepState, item["state"]))
        for item in _items(report.get("steps"))
        if item.get("title") and item.get("state") in ("todo", "doing", "done")
    )
    percent = report.get("percent")
    if not isinstance(percent, int):
        done, total = progress.get("completed"), progress.get("total")
        percent = None
        if steps:
            percent = 100 * sum(step.state == "done" for step in steps) // len(steps)
        elif isinstance(done, int) and isinstance(total, int) and total > 0:
            percent = min(100, 100 * max(0, done) // total)
    found = Report(
        percent,
        _text(report.get("now"))
        or next((step.title for step in steps if step.state == "doing"), None),
        _text(report.get("next")),
        steps,
        _moment(report.get("due")),
        _moment(report.get("at")),
    )
    return None if found.percent is None and found.at is None else found


def _mapping(value: JsonValue | None) -> JsonObject:
    return value if isinstance(value, dict) else {}


def _items(value: JsonValue | None) -> list[dict[str, JsonValue]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: JsonValue | None) -> str | None:
    return value if isinstance(value, str) and value else None


def _moment(value: JsonValue | None) -> datetime | None:
    try:
        found = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return found if found is not None and found.tzinfo is not None else None
