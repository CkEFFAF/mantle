"""Relocate untrusted text selections after editing. Start and end use Unicode code points."""

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256

CONTEXT = 32
MAX_CANDIDATES = 1024


@dataclass(frozen=True, slots=True)
class TextAnchor:
    quote: str
    prefix: str
    suffix: str
    start: int
    end: int
    content_hash: str

    @classmethod
    def capture(cls, text: str, start: int, end: int) -> "TextAnchor":
        if not 0 <= start < end <= len(text):
            raise ValueError("Expected a nonempty selection within text")
        return cls(
            text[start:end],
            text[max(0, start - CONTEXT) : start],
            text[end : end + CONTEXT],
            start,
            end,
            sha256(text.encode()).hexdigest(),
        )


@dataclass(frozen=True, slots=True)
class Match:
    start: int
    end: int
    distance: int


def costs(pattern: str, text: str, *, substring: bool) -> Iterator[int]:
    """Levenshtein distance to every prefix, optionally ignoring text before the match."""
    eq: dict[str, int] = {}
    for pos, char in enumerate(pattern):
        eq[char] = eq.get(char, 0) | (1 << pos)
    score = len(pattern)
    mask = (1 << score) - 1
    high = 1 << (score - 1)
    positive, negative = mask, 0
    for char in text:
        exact = eq.get(char, 0)
        vertical = exact | negative
        horizontal = (((exact & positive) + positive) ^ positive) | exact
        plus = negative | ~(horizontal | positive)
        minus = positive & horizontal
        if plus & high:
            score += 1
        elif minus & high:
            score -= 1
        yield score
        plus = ((plus << 1) | int(not substring)) & mask
        minus = (minus << 1) & mask
        positive = (minus | ~(vertical | plus)) & mask
        negative = plus & vertical


def _windows(quote: str, text: str, limit: int) -> Iterator[tuple[int, int]]:
    """At most k edits leave one of k+1 non-overlapping pieces intact."""
    size = len(quote)
    spans = []
    for i in range(limit + 1):
        offset = i * size // (limit + 1)
        piece = quote[offset : (i + 1) * size // (limit + 1)]
        j = text.find(piece)
        while j != -1:
            center = j - offset
            spans.append((max(0, center - limit), min(len(text), center + size + limit)))
            if len(spans) > MAX_CANDIDATES:
                yield 0, len(text)
                return
            j = text.find(piece, j + 1)
    left = right = 0
    for a, b in sorted(spans):
        if a > right:
            if right > left:
                yield left, right
            left = a
        right = max(right, b)
    if right > left:
        yield left, right


def _candidates(quote: str, text: str) -> Iterator[Match]:
    size = len(quote)
    index = text.find(quote)
    if index != -1:
        while index != -1:
            yield Match(index, index + size, 0)
            index = text.find(quote, index + 1)
        return
    limit = size // 10
    if limit == 0 or len(text) < size - limit:
        return
    # First find the best closing positions, then recover starts in bounded windows.
    best = limit
    ends: list[int] = []
    for left, right in _windows(quote, text, limit):
        for end, cost in enumerate(costs(quote, text[left:right], substring=True), left + 1):
            if cost < best:
                best = cost
                ends.clear()
            if cost == best and len(ends) <= MAX_CANDIDATES:
                ends.append(end)
    if len(ends) > MAX_CANDIDATES:
        return
    for end in ends:
        window = text[max(0, end - size - best) : end][::-1]
        for length, cost in enumerate(costs(quote[::-1], window, substring=False), 1):
            if cost == best:
                yield Match(end - length, end, best)


def _same(a: str, b: str) -> int:
    for i, (left, right) in enumerate(zip(a, b, strict=False)):
        if left != right:
            return i
    return min(len(a), len(b))


def relocate(anchor: TextAnchor, text: str) -> Match | None:
    """A fuzzy match is for display only. Tied candidates stay orphaned."""
    if not anchor.quote:
        return None
    if sha256(text.encode()).hexdigest() == anchor.content_hash:
        if (
            0 <= anchor.start < anchor.end <= len(text)
            and text[anchor.start : anchor.end] == anchor.quote
        ):
            return Match(anchor.start, anchor.end, 0)
        return None
    best = -1
    answer = None
    for count, candidate in enumerate(_candidates(anchor.quote, text), 1):
        if count > MAX_CANDIDATES:
            return None
        left = text[max(0, candidate.start - CONTEXT) : candidate.start][::-1]
        right = text[candidate.end : candidate.end + CONTEXT]
        score = _same(left, anchor.prefix[::-1]) + _same(right, anchor.suffix)
        if score > best:
            best, answer = score, candidate
        elif score == best:
            answer = None
    return answer
