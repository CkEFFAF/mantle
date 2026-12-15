"""Bounded, data-only handoff for an unattended run (m18)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.trust import external_text


@dataclass(frozen=True, slots=True)
class PreviousRun:
    id: UUID
    ended_at: datetime
    status: str
    summary: str | None = field(repr=False)
    checkpoint: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class WakeFacts:
    previous: PreviousRun | None = None
    trigger: str | None = None
    remaining_tokens: int | None = None
    changes: tuple[tuple[str, bool, int], ...] = ()
    approvals: int = 0
    approval_result: str | None = None
    questions: tuple[UUID, ...] = ()
    waiting_tasks: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class WakePacket:
    task_id: UUID
    cause: str
    goal: str
    last_state: str
    changes_since: tuple[str, ...]
    constraints: tuple[str, ...]
    open_questions: tuple[str, ...]
    # Transient model output belongs only in the escaped and budgeted fragment.
    # Never replicate it in a checkpoint, conversation or task description.
    continuation: str = field(default="", repr=False)
    # Free-form titles and trigger names are never a second path around isolation.
    prompt_cause: str | None = None
    prompt_goal: str | None = None

    def checkpoint(self, epoch: int) -> JsonObject:
        return {
            "lease_epoch": epoch,
            "cause": self.cause,
            "goal": self.goal,
            "last_state": self.last_state,
            "changes_since": list(self.changes_since),
            "constraints": list(self.constraints),
            "open_questions": list(self.open_questions),
        }

    def notice(self) -> JsonObject:
        # A conversation may have more readers than the task. Keep the
        # visible system notice free of titles, model text and account data.
        return {
            "type": "notice",
            "kind": "wake",
            "level": "info",
            "text": "任务已唤醒，正在接续上次进度。",
        }

    def render(self, count: Callable[[str], int], budget: int) -> str:
        """Recount after escaping. Never clip an external tag or mandatory task input."""
        result = ""
        lines = (
            "Wake: " + (self.prompt_cause or self.cause),
            "Last: " + self.last_state,
            "Goal: " + (self.prompt_goal or self.goal),
            *self.constraints,
            *self.open_questions,
            *self.changes_since,
        )
        selected: list[str] = []

        def wrap(line: str) -> str:
            return external_text("\n".join((*selected, line)), "untrusted", f"task:{self.task_id}")

        for index, line in enumerate(lines):
            if index == 1 and self.continuation:
                # A long summary must yield to the current task. Fit an excerpt
                # using the caller's actual estimator and preserve both ends.
                low, high = 0, len(self.continuation)

                def excerpt(size: int) -> str:
                    if size >= len(self.continuation):
                        return "Previous result: " + self.continuation
                    edge = size // 2
                    return (
                        "Previous result: "
                        + self.continuation[: size - edge]
                        + "…"
                        + self.continuation[len(self.continuation) - edge :]
                    )

                while low < high:
                    mid = (low + high + 1) // 2
                    if count(wrap(excerpt(mid))) <= budget:
                        low = mid
                    else:
                        high = mid - 1
                if low >= min(12, len(self.continuation)):
                    result = wrap(excerpt(low))
                    selected.append(excerpt(low))
            text = wrap(line)
            if count(text) <= budget:
                selected.append(line)
                result = text
        return result
