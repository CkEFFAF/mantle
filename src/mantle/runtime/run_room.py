"""Makes room in a long run, so its own earlier steps do not fill the model's window."""

from collections.abc import Sequence
from dataclasses import replace

from .model import Message

KEPT = 12
"""The newest messages, which are never shortened."""
_LONG = 600
_CLEARED = "[Older output, left out to make room. Run the tool again if you need it.]"
_DROPPED = (
    "Your earliest steps in this run were left out to make room. They did happen: check the "
    "current state before you repeat anything that writes."
)


def shorten(suffix: Sequence[Message]) -> tuple[Message, ...] | None:
    """The run's own messages with less in them, or ``None`` when nothing more can go.

    Old tool output goes first, then the older half of the steps. What the user said stays, and so
    does recalled memory, which has to be checked again on every turn.
    """
    old = max(0, len(suffix) - KEPT)
    cleared = tuple(
        _clear(message) if index < old else message for index, message in enumerate(suffix)
    )
    if cleared != tuple(suffix):
        return cleared
    # The last step stays, and an earlier note is replaced, so every call returns less than it got.
    steps = _steps([message for message in suffix if message.content != _DROPPED])
    droppable = [index for index in range(len(steps) - 1) if _droppable(steps[index])]
    if not droppable:
        return None
    gone = set(droppable[: (len(droppable) + 1) // 2])
    kept = [message for index, step in enumerate(steps) if index not in gone for message in step]
    return (Message("user", _DROPPED, trust="internal"), *kept)


def _clear(message: Message) -> Message:
    if message.role == "tool" and not _recalled(message) and len(message.content) > _LONG:
        return replace(message, content=_CLEARED)
    if message.reasoning:
        message = replace(message, reasoning="")
    if any(len(call.arguments) > _LONG for call in message.tool_calls):
        calls = tuple(
            replace(call, arguments="{}") if len(call.arguments) > _LONG else call
            for call in message.tool_calls
        )
        return replace(message, tool_calls=calls)
    return message


def _steps(suffix: Sequence[Message]) -> list[list[Message]]:
    """A call and its results belong together: a model refuses one without the other."""
    steps: list[list[Message]] = []
    for message in suffix:
        if message.role == "tool" and steps:
            steps[-1].append(message)
        else:
            steps.append([message])
    return steps


def _droppable(step: list[Message]) -> bool:
    first = step[0]
    if first.role == "user":
        return first.trust == "internal"
    return not any(_recalled(message) for message in step)


def _recalled(message: Message) -> bool:
    return message.recall is not None and bool(message.recall.pieces)
