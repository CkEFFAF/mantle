"""Long tool output in pieces of the original text (0011 §4.8).

Output from outside may reach the model as it is only in pieces of at most ``RAW_TOKENS``. A
longer result therefore shows its beginning and end, and ``result.more`` reads on from there.
Nobody retells it, so nothing is lost or waited for. Web pages, mail and connectors are not
handled here: they still go through the isolated reader, whatever their length.
"""

from collections.abc import Container, Iterable, Mapping
from dataclasses import replace
from typing import cast

from pydantic import JsonValue

from mantle.core.trust import RefId

from .tools import Tool, ToolContext, ToolError, ToolResult

RESULT_MORE = "result.more"
AGENT_MORE = "mantle." + RESULT_MORE
"""Its name for a local agent."""
RAW_BYTES = 5_988
"""Exactly what the reader lets through as 2,000 tokens, at its 3 bytes per token. Any less would
cut text that may stay whole."""
_NOTE_BYTES = 200
_HEAD = 3
"""One part in so many shows the beginning; commands say what matters at the end."""
KEPT = 16
KEPT_CHARS = 400_000
_MARKED = ("web:", "email:", "connector:")


def marked(sources: Iterable[str]) -> bool:
    """Whether it came from outside the user's own machines and chats."""
    return any(source.startswith(_MARKED) for source in sources)


def pageable(name: str, result: ToolResult) -> bool:
    """Skills and recalled memory can be withdrawn while the run goes on, so no copy is kept."""
    return (
        result.trust == "untrusted"
        and result.question is None
        and result.recall is None
        and not name.startswith(("skill.", "memory."))
        and name != "refs.open"
        and not marked(result.isolation_sources())
    )


class LongResults:
    """The long results of one run. They live in memory only and end with it."""

    def __init__(self, prefix: str = "r", tool: str = RESULT_MORE) -> None:
        """``prefix`` tells runs apart where one session holds the notes of several."""
        self._prefix, self._tool = prefix, tool
        self._kept: dict[str, ToolResult] = {}
        self._given: dict[str, ToolResult] = {}
        """What the run began with. It stays until it is withdrawn."""
        self._next = 1

    def give(self, text: str, references: tuple[RefId, ...], most: int = RAW_BYTES) -> str:
        """A message or note the run begins with, or is sent while it works."""
        result = ToolResult(text, trust="untrusted", references=references)
        return self._fit(result, self._given, min(most, RAW_BYTES)).content

    def withdraw(self, live: Container[RefId], given: Iterable[RefId]) -> None:
        """Forget what the run was given from sources that are no longer there."""
        gone = {ref for ref in given if ref not in live}
        self._given = {
            key: kept for key, kept in self._given.items() if not gone.intersection(kept.references)
        }

    def shorten(self, result: ToolResult) -> ToolResult:
        short = self._fit(result, self._kept, RAW_BYTES)
        while len(self._kept) > KEPT:
            del self._kept[next(iter(self._kept))]
        return short

    def _fit(self, result: ToolResult, kept: dict[str, ToolResult], most: int) -> ToolResult:
        text = result.content.encode("utf-8", "replace").decode()
        if len(text.encode()) <= most:
            return result
        room = most - _NOTE_BYTES
        head = _cut(text, room // _HEAD)
        tail = _cut(text[::-1], room - room // _HEAD)[::-1]
        key, self._next = f"{self._prefix}{self._next}", self._next + 1
        kept[key] = replace(result, content=text[:KEPT_CHARS], files=())
        start, end = len(head), len(text) - len(tail)
        note = (
            f"\n[characters {start}-{end} of {len(text)} are left out here; "
            f'read on with {self._tool} {{"id":"{key}","offset":{start}}}]\n'
        )
        return replace(result, content=head + note + tail)

    def source(self, key: JsonValue) -> tuple[RefId, ...]:
        kept = self._kept.get(str(key)) or self._given.get(str(key))
        return () if kept is None else kept.references

    async def more(self, call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        key = str(args["id"])
        kept = self._kept.get(key) or self._given.get(key)
        if kept is None:
            raise ToolError("That output is no longer kept. Run the tool again.")
        text, offset = kept.content, cast(int, args.get("offset", 0))
        if offset >= len(text):
            raise ToolError(f"The output ends at character {len(text)}.")
        piece = _cut(text[offset:], RAW_BYTES - _NOTE_BYTES)
        end = offset + len(piece)
        note = "" if end >= len(text) else f"\n[more from offset {end} of {len(text)}]"
        return replace(kept, content=piece + note, ok=True)

    def tool(self) -> Tool:
        return Tool(
            self._tool,
            "Read on in a long tool result or message of this run where characters are left out, "
            "without running a tool again.",
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "minLength": 1, "maxLength": 16},
                    "offset": {"type": "integer", "minimum": 0},
                },
                "required": ["id", "offset"],
                "additionalProperties": False,
            },
            "read",
            self.more,
        )


def _cut(text: str, room: int) -> str:
    """The longest beginning that takes at most ``room`` bytes."""
    return text[:room].encode()[:room].decode("utf-8", "ignore")
