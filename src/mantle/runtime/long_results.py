"""Long tool output in pieces of the original text (0011 §4.8).

Output from outside may reach the model as it is only in pieces of at most ``RAW_TOKENS``. A
longer result therefore shows its beginning and end, and ``result.more`` reads on from there.
Nobody retells it, so nothing is lost or waited for. Web pages, mail and connectors are not
handled here: they still go through the isolated reader, whatever their length.
"""

from collections.abc import Mapping
from dataclasses import replace
from typing import cast

from pydantic import JsonValue

from .tools import Tool, ToolContext, ToolError, ToolResult

RESULT_MORE = "result.more"
RAW_BYTES = 5_900
"""Just under the 2,000 tokens the reader lets through, at its 3 bytes per token."""
_NOTE_BYTES = 200
_HEAD = 3
"""One part in so many shows the beginning; commands say what matters at the end."""
KEPT = 16
KEPT_CHARS = 400_000
_MARKED = ("web:", "email:", "connector:")


def pageable(name: str, result: ToolResult) -> bool:
    """Skills and recalled memory can be withdrawn while the run goes on, so no copy is kept."""
    return (
        result.trust == "untrusted"
        and result.question is None
        and result.recall is None
        and not name.startswith(("skill.", "memory."))
        and name != "refs.open"
        and not any(source.startswith(_MARKED) for source in result.isolation_sources())
    )


class LongResults:
    """The long results of one run. They live in memory only and end with it."""

    def __init__(self) -> None:
        self._kept: dict[str, ToolResult] = {}
        self._next = 1

    def shorten(self, result: ToolResult) -> ToolResult:
        text = result.content.encode("utf-8", "replace").decode()
        if len(text.encode()) <= RAW_BYTES:
            return result
        room = RAW_BYTES - _NOTE_BYTES
        head = _cut(text, room // _HEAD)
        tail = _cut(text[::-1], room - room // _HEAD)[::-1]
        key, self._next = f"r{self._next}", self._next + 1
        self._kept[key] = replace(result, content=text[:KEPT_CHARS], files=())
        while len(self._kept) > KEPT:
            del self._kept[next(iter(self._kept))]
        start, end = len(head), len(text) - len(tail)
        note = (
            f"\n[characters {start}-{end} of {len(text)} are left out here; "
            f'read on with {RESULT_MORE} {{"id":"{key}","offset":{start}}}]\n'
        )
        return replace(result, content=head + note + tail)

    async def more(self, call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        kept = self._kept.get(str(args["id"]))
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
            RESULT_MORE,
            "Read on in a long tool result of this run without running that tool again.",
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "minLength": 1, "maxLength": 12},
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
