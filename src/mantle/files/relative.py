"""Verify Yjs item-relative endpoints against visible Unicode characters."""

import base64
from collections.abc import Iterator
from dataclasses import dataclass

from pycrdt import (
    ContentAttribute,
    Decoder,
    IdMap,
    IdSet,
    Text,
    TransactionEvent,
    XmlElement,
    XmlFragment,
    XmlText,
    write_var_uint,
)

from mantle.substrate.library_protocol import Document, Invalid

from .anchors import Match
from .documents import _load, merged

type Point = tuple[int, int]


def _point(encoded: str, assoc: bytes) -> Point:
    # Y.encodeRelativePosition: 0, varUint(client), varUint(clock), varInt(assoc).
    # The editor binds both ends to characters, never a root or a container.
    try:
        raw = base64.b64decode(encoded, validate=True)
        decoder = Decoder(raw[1:-1])
        client, clock = decoder.read_var_uint(), decoder.read_var_uint()
    except (ValueError, RuntimeError, IndexError):
        raise Invalid from None
    if (
        client >= 2**53
        or clock >= 2**32
        or raw != b"\x00" + write_var_uint(client) + write_var_uint(clock) + assoc
    ):
        raise Invalid
    return client, clock


def runs(node: XmlFragment | XmlElement) -> Iterator[XmlText]:
    for child in node.children:
        if isinstance(child, XmlElement):
            yield from runs(child)
        elif isinstance(child, XmlText):
            yield child


def rich_text(node: XmlText) -> str:
    return "".join(text for text, _ in node.diff() if isinstance(text, str))


def _spans(state: bytes, rich: bool) -> Iterator[tuple[Text | XmlText, str]]:
    doc = _load(state)
    if rich:
        root = doc.get("body", type=XmlFragment)
        if not isinstance(root, XmlFragment):
            raise Invalid
        for node in runs(root):
            yield node, rich_text(node)
    else:
        body = doc.get("body", type=Text)
        if not isinstance(body, Text) or any(not isinstance(v, str) for v, _ in body.diff()):
            raise Invalid
        yield body, str(body)


def visible(row: Document) -> str:
    return "\n".join(value for _, value in _spans(merged(row), row.format == "richtext"))


def _removed(node: Text | XmlText, begin: int, end: int, point: Point) -> bool:
    # Work only on a disposable copy. A transaction's delete set contains exactly
    # the newly removed item IDs, excluding old tombstones. This avoids treating
    # Yrs UTF-8 offsets as Yjs UTF-16 clocks after mixed-script edits.
    found = False

    def observe(event: TransactionEvent) -> None:
        nonlocal found
        ids = IdMap.from_set(
            IdSet.decode(
                event.delete_set  # type: ignore[attr-defined]
            ),
            [ContentAttribute("selected", True)],
        )
        found = ids.contains(*point)

    subscription = node.doc.observe(observe)
    try:
        del node[begin:end]
    finally:
        node.doc.unobserve(subscription)
    return found


@dataclass(frozen=True, slots=True)
class _Selection:
    state: bytes
    rich: bool
    first: Point
    last: Point

    def matches(self, start: int, quote: str) -> bool:
        for node, value in _spans(self.state, self.rich):
            if start >= len(value):
                start -= len(value) + 1
                continue
            if start < 0 or not value.startswith(quote, start):
                return False
            left = len(value[:start].encode())
            right = left + len(quote.encode())
            if len(quote) == 1:
                return self.last == (
                    self.first[0],
                    self.first[1] + int(ord(quote) > 0xFFFF),
                ) and _removed(node, left, right, self.first)
            # Probe in reverse order so removing the last character keeps left intact.
            return _removed(node, right - len(quote[-1].encode()), right, self.last) and _removed(
                node, left, left + len(quote[0].encode()), self.first
            )
        return False

    def position(self, text: str, character: str, point: Point) -> int | None:
        lo, hi = text.find(character), text.rfind(character)
        if lo < 0:
            return None
        while lo < hi:
            mid = (lo + hi) // 2
            if self.before(mid + 1, point):
                hi = mid
            else:
                lo = mid + 1
        # A missing ID also converges at hi. matches() proves both endpoints
        # and the shared node before we return any displayable range.
        return lo if text[lo] == character else None

    def before(self, stop: int, point: Point) -> bool:
        for node, value in _spans(self.state, self.rich):
            if stop <= 0:
                break
            if value and _removed(node, 0, len(value[:stop].encode()), point):
                return True
            stop -= len(value) + 1
        return False


def resolve(
    row: Document, text: str, quote: str, start: int, first: str, last: str, *, capture: bool
) -> Match | None:
    selection = _Selection(
        merged(row), row.format == "richtext", _point(first, b"\0"), _point(last, b"A")
    )
    if text.startswith(quote, start) and selection.matches(start, quote):
        return Match(start, start + len(quote), 0)
    if capture:
        return None
    moved = text.find(quote)
    if moved >= 0 and moved != start and selection.matches(moved, quote):
        return Match(moved, moved + len(quote), 0)
    # Internal edits may change the selected text without deleting either end.
    # The discussion stays attached. Only an unchanged quote may be applied.
    left = selection.position(text, quote[0], selection.first)
    right = selection.position(text, quote[-1], selection.last)
    if (
        left is None
        or right is None
        or left > right
        or not selection.matches(left, text[left : right + 1])
    ):
        return None
    return Match(left, right + 1, 0)
