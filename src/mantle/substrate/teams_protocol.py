"""Several bots on one request: who leads, which parts are out, when all are back (0022).

A team is not stored by itself. The task of the bot that leads carries the members in
``created_by``; everything handed over from it carries the same ``root``. All that depends on
where a team stands (the wake, the card, notices, routing) is read from those tasks here.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from .tasks_protocol import (
    HANDOFF_REPLY_SOURCE,
    HANDOFF_SOURCE,
    REPLY_ID,
    TEAM,
    TEAM_STOPPED,
    TERMINAL,
    Task,
)

type TeamState = Literal["splitting", "working", "merging", "done", "stopped", "failed"]
RESULTS = "results"
"""``created_by`` key of a wake: the parts whose results it brought to the lead."""
LATE = "late"
"""``created_by`` key of a wake: the parts it said are held up."""
LATE_ID = "late_task_id"
"""``created_by`` key of a part: the id of the wake that says it is held up."""
LATE_AFTER = timedelta(minutes=5)
HELD_UP = ("device", "quota")
"""What a part can wait for without anyone being asked, perhaps for ever."""
TOGETHER = "together"
"""``provenance`` key of a message to several bots: as a team, or each for itself."""


def _id(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _ids(value: object) -> tuple[UUID, ...]:
    return tuple(k for v in value if (k := _id(v))) if isinstance(value, list) else ()


def team_members(task: Task) -> tuple[UUID, ...]:
    """The bots the user named, the lead first. Empty for work outside a team."""
    return _ids(task.created_by.get(TEAM))


def root_of(task: Task) -> UUID:
    return _id(task.created_by.get("root")) or task.id


@dataclass(frozen=True, slots=True)
class Team:
    root: Task
    rows: tuple[Task, ...]
    """Every task of the request, oldest first."""

    @property
    def lead(self) -> UUID:
        return self.root.bot_id

    @property
    def members(self) -> tuple[UUID, ...]:
        """Those named, and those the work was handed to on the way."""
        found = dict.fromkeys(team_members(self.root))
        found.update(dict.fromkeys(task.bot_id for task in self.rows))
        return tuple(found)

    @property
    def active(self) -> tuple[Task, ...]:
        """At work, or about to go on once a command it left running is over."""
        return tuple(
            task
            for task in self.rows
            if task.status not in TERMINAL or (task.background and task.status != "cancelled")
        )

    @property
    def leading(self) -> tuple[Task, ...]:
        """What the lead did for the user: the split, later words of the user, the merge."""
        return tuple(
            task
            for task in self.rows
            if task.bot_id == self.lead and task.created_by.get("source") != HANDOFF_SOURCE
        )

    @property
    def stopped(self) -> bool:
        """By the user: the whole team, or the lead, without whom nobody would merge."""
        return (
            self.root.created_by.get(TEAM_STOPPED) is True or self.leading[-1].status == "cancelled"
        )

    @property
    def parts(self) -> tuple[Task, ...]:
        """What the lead handed out and wants back."""
        return tuple(
            task
            for task in self.rows
            if task.created_by.get("source") == HANDOFF_SOURCE
            and task.created_by.get("id") == str(self.lead)
            and _id(task.created_by.get(REPLY_ID))
        )

    def result_of(self, part: Task) -> Task:
        """The member's newest task on its part: what it handed on may have come back since."""
        return self.work_on(part)[-1]

    def work_on(self, part: Task) -> tuple[Task, ...]:
        """What the bot of the part did for it, oldest first."""
        own = [t for t in self.rows if t.bot_id == part.bot_id and self.part_of(t) == part]
        return tuple(own) or (part,)

    def part_of(self, task: Task) -> Task | None:
        """The part a task belongs to, through whatever its bot passed on in turn."""
        known, parts = {t.id: t for t in self.rows}, {t.id for t in self.parts}
        current: Task | None = task
        for _ in range(len(self.rows)):
            if current is None or current.id in parts:
                return current
            current = known.get(current.parent_id) if current.parent_id else None
        return None

    def _listed(self, key: str) -> set[UUID]:
        return {k for task in self.rows for k in _ids(task.created_by.get(key))}

    @property
    def told(self) -> tuple[Task, ...]:
        """Parts whose results the lead has been woken with."""
        known = self._listed(RESULTS)
        return tuple(part for part in self.parts if part.id in known)

    def held_up(self, now: datetime) -> tuple[Task, ...]:
        """Unfinished tasks of others that nobody can move on by answering."""
        return tuple(
            task
            for task in self.active
            if task.bot_id != self.lead
            and task.status == "waiting"
            and task.waiting_on in HELD_UP
            and now - task.updated_at >= LATE_AFTER
        )

    def owed(self) -> tuple[Task, ...]:
        """Finished work one member did for another who has not been told yet."""
        known = {task.id for task in self.rows}
        return tuple(
            task
            for task in self.rows
            if task.created_by.get("source") == HANDOFF_SOURCE
            and task.created_by.get("id") != str(self.lead)
            and task.status in ("done", "failed")
            and (reply := _id(task.created_by.get(REPLY_ID)))
            and reply not in known
        )

    def back(self) -> tuple[Task, ...]:
        """Parts that are over and that the lead has not heard about."""
        told = self._listed(RESULTS)
        busy = {part.id for task in self.active if (part := self.part_of(task))}
        return tuple(
            part
            for part in self.parts
            if part.status in TERMINAL and part.id not in told and part.id not in busy
        )

    def newly_late(self, now: datetime) -> tuple[Task, ...]:
        told = self._listed(LATE)
        found = {part.id: part for task in self.held_up(now) if (part := self.part_of(task))}
        return tuple(part for key, part in found.items() if key not in told)

    @property
    def open(self) -> bool:
        """Something is still being done, or the lead is about to be told."""
        return not self.stopped and bool(self.active or self.back() or self.owed())

    @property
    def state(self) -> TeamState:
        """Where the whole stands, for the card."""
        if self.stopped:
            return "stopped"
        if self.open:
            if any(is_merge(task) for task in self.active):
                return "merging"
            return "working" if self.parts else "splitting"
        return "failed" if self.leading[-1].status == "failed" else "done"


def teams_in(rows: Iterable[Task]) -> list[Team]:
    """The teams among a chat's tasks, oldest first."""
    ordered = sorted(rows, key=lambda task: (task.created_at, task.id))
    grouped: dict[UUID, list[Task]] = {}
    for task in ordered:
        if team_members(task):
            grouped.setdefault(root_of(task), []).append(task)
    return [
        Team(root, tuple(tasks))
        for key, tasks in grouped.items()
        if (root := next((task for task in tasks if task.id == key), None))
    ]


def team_of(rows: Sequence[Task], task: Task) -> Team | None:
    key = root_of(task)
    return next((team for team in teams_in(rows) if team.root.id == key), None)


def is_merge(task: Task) -> bool:
    return task.created_by.get("source") == HANDOFF_REPLY_SOURCE and RESULTS in task.created_by
