"""What became of each adopted opinion in the next version (0018 §8).

Only the words are compared. Whether a change is right is for the owner, or another review, to say.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from pydantic import JsonValue

from mantle.core.protocol import JsonObject

type State = Literal["changed", "removed", "near", "same", "own"]
"""The quoted words changed or went away; they stand but the text beside them changed; nothing
there changed; or the owner's own words, which name no place."""
_PIECE = re.compile(r"[^\n。！？；]*[。！？；]+[”’」』）)]*|[^\n]+")
_EXACT = 4_000
"""Above this many sentences, frequent ones no longer anchor the comparison, to stay quick."""
_SHOWN = 1_200
MAX_SHOWN = 60


@dataclass(frozen=True, slots=True)
class Change:
    """Two stretches of text that differ. Offsets: the old text, then the new one."""

    old: tuple[int, int]
    new: tuple[int, int]
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class Outcome:
    state: State
    before: str = ""
    after: str = ""


@dataclass(frozen=True, slots=True)
class _Pieces:
    text: str
    spans: list[tuple[int, int]]

    @classmethod
    def of(cls, text: str) -> "_Pieces":
        return cls(text, [m.span() for m in _PIECE.finditer(text) if m.group().strip()])

    def keys(self) -> list[str]:
        return ["".join(self.text[a:b].split()) for a, b in self.spans]

    def cover(self, first: int, last: int) -> tuple[int, int]:
        """Offsets of these pieces; for none of them, the point where they would stand."""
        if first < last:
            return self.spans[first][0], self.spans[last - 1][1]
        at = self.spans[first][0] if first < len(self.spans) else len(self.text)
        return at, at


def _short(text: str) -> str:
    text = text.strip()
    return text if len(text) <= _SHOWN else text[:_SHOWN] + "…"


def compared(old: str, new: str) -> list[Change]:
    a, b = _Pieces.of(old), _Pieces.of(new)
    matcher = SequenceMatcher(
        None, a.keys(), b.keys(), autojunk=max(len(a.spans), len(b.spans)) > _EXACT
    )
    return [
        Change(was, now, old[slice(*was)].strip(), new[slice(*now)].strip())
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
        for was, now in ((a.cover(i1, i2), b.cover(j1, j2)),)
    ]


def _around(text: str, start: int, end: int) -> tuple[int, int]:
    """The lines the passage stands in, with the one before and the one after."""
    lines = [m.span() for m in re.finditer(r"[^\n]*\S[^\n]*", text)]
    held = [n for n, (a, b) in enumerate(lines) if a < end and b > start]
    if not held:
        return start, end
    return lines[max(0, held[0] - 1)][0], lines[min(len(lines) - 1, held[-1] + 1)][1]


def _closest(quote: str, after: str) -> str:
    """The part of a longer new passage that took the place of the quote."""
    pieces = _Pieces.of(after)
    if len(pieces.spans) < 3 or len(after) <= 2 * len(quote) + 80:
        return _short(after)
    texts = [after[a:b].strip() for a, b in pieces.spans[:200]]
    score, best = max(
        (SequenceMatcher(None, quote, text, autojunk=False).ratio(), n)
        for n, text in enumerate(texts)
    )
    return _short(texts[best] if score >= 0.35 else after)


def outcome(old: str, new: str, changes: Sequence[Change], start: int, end: int) -> Outcome:
    quote = old[start:end]
    for change in changes:
        a, b = change.old
        if a < end and b > start:
            if "".join(quote.split()) in "".join(change.after.split()):
                return Outcome("near", _short(change.before), _short(change.after))
            if not change.after:
                return Outcome("removed", _short(quote))
            return Outcome("changed", _short(quote), _closest(quote, change.after))
    first, last = _around(old, start, end)
    beside = [c for c in changes if c.old[0] <= last and c.old[1] >= first]
    if not beside:
        return Outcome("same", _short(quote))
    near = min(beside, key=lambda c: max(c.old[0] - end, start - c.old[1], 0))
    return Outcome("near", _short(near.before), _short(near.after))


def unasked(changes: Sequence[Change], spans: Sequence[tuple[int, int]], old: str) -> list[Change]:
    """Changes away from every place an adopted opinion was about."""
    named = [_around(old, *span) for span in spans]
    return [
        c
        for c in changes
        if not any(c.old[0] <= last and c.old[1] >= first for first, last in named)
    ]


def brief(
    old: str, new: str, asked: Sequence[JsonObject], spans: Sequence[tuple[int, int]]
) -> JsonObject:
    """What a reviewer of the changes alone gets, and the places in the new text they may quote."""
    changes = compared(old, new)
    places = [list(_around(new, *c.new)) for c in changes] + [
        list(p) for p in _stood(old, new, spans)
    ]
    return {
        "asked": list(asked),
        "changes": [
            {"before": c.before[:_SHOWN], "after": c.after[:_SHOWN]} for c in changes[:MAX_SHOWN]
        ],
        "places": [list[JsonValue](place) for place in places],
    }


def _stood(old: str, new: str, spans: Sequence[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Quoted passages that are still there word for word: they may be what was not done."""
    for start, end in spans:
        at = new.find(old[start:end])
        if at >= 0:
            yield at, at + end - start
