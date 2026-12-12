"""Compare text relocation with a full Levenshtein matrix and random edits."""

from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mantle.files.anchors import Match, TextAnchor, _candidates, costs, relocate


def naive(pattern, text, substring):
    row = list(range(len(pattern) + 1))
    distances = []
    for index, ch in enumerate(text, 1):
        prev, row = row, [0 if substring else index]
        for col, target in enumerate(pattern, 1):
            row.append(min(row[-1] + 1, prev[col] + 1, prev[col - 1] + int(ch != target)))
        distances.append(row[-1])
    return distances


alphabet = "A汉语🚲乙🧪\u0301\r\nxy\t "
word = st.text(alphabet, min_size=1, max_size=60)


@settings(max_examples=400, derandomize=True, deadline=None)
@given(word, st.text(alphabet, max_size=80), st.booleans())
def test_bit_vectors_against_full_levenshtein(pattern, text, substring):
    assert list(costs(pattern, text, substring=substring)) == naive(pattern, text, substring)


@settings(max_examples=160, derandomize=True, deadline=None)
@given(st.text(alphabet, min_size=10, max_size=22), st.data())
def test_every_minimal_approximate_anchor(quote, data):
    mutated = list(quote)
    for _ in range(data.draw(st.integers(0, 3))):
        pos = data.draw(st.integers(0, len(mutated) - 1))
        mutated[pos : pos + 1] = data.draw(st.text(alphabet, max_size=2))
    text = "甲" + "".join(mutated) + "⚡"
    found = set(_candidates(quote, text))
    distances = [
        (start, end, d)
        for start in range(len(text))
        for end, d in enumerate(naive(quote, text[start:], False), start + 1)
    ]
    best = min(x[2] for x in distances)
    expected = {Match(a, b, d) for a, b, d in distances if d == best and d * 10 <= len(quote)}
    assert found == expected


@settings(max_examples=200, derandomize=True, deadline=None)
@given(
    word,
    word,
    word,
    st.lists(
        st.tuples(st.booleans(), st.integers(0, 128), st.text(alphabet, max_size=6)),
        min_size=1,
        max_size=20,
    ),
)
def test_all_untouched_unique_quotes_move_with_edits(prefix, middle, suffix, edits):
    q = "「" + middle + "」"
    a = TextAnchor.capture(prefix + q + suffix, len(prefix), len(prefix) + len(q))
    for left, position, replacement in edits:
        side = prefix if left else suffix
        pos = position % (len(side) + 1)
        side = side[:pos] + replacement + side[pos + 1 :]
        if left:
            prefix = side
        else:
            suffix = side
        assert relocate(a, prefix + q + suffix) == Match(len(prefix), len(prefix) + len(q), 0)


def test_duplicate_context_orphan_and_quote_retention():
    src = "甲\n风向🌤\n一"
    anchor = TextAnchor.capture(src, 2, 5)
    assert relocate(anchor, "风向🌤\n乙 " + src) == Match(8, 11, 0)
    assert relocate(anchor, src + src) is None
    assert relocate(anchor, "甲\n\n一") is None
    assert anchor.quote == "风向🌤"
    assert relocate(replace(anchor, start=1), src) is None


@pytest.mark.parametrize("after", ["Abridgework-B", "Abridgewrk-B", "Abridgeworks-B"])
def test_ten_percent_boundary(after):
    q = "bridgework"
    anchor = TextAnchor.capture("A" + q + "-B", 1, 1 + len(q))
    match = relocate(anchor, after)
    assert match is not None and 0 <= match.distance <= 1
    assert relocate(anchor, "AbrXXgework-B") is None


def test_invalid_selections():
    for span in ((-1, 1), (0, 0), (2, 1), (0, 5)):
        with pytest.raises(ValueError):
            TextAnchor.capture("abc", *span)


@settings(max_examples=180, derandomize=True, deadline=None)
@given(st.text(alphabet, min_size=10, max_size=70), st.data())
def test_matching_after_edits_and_disjoint_candidates(quote, data):
    variants = []
    for _ in range(2):
        pos = data.draw(st.integers(0, len(quote) - 1))
        variants.append(quote[:pos] + data.draw(st.text(alphabet, max_size=3)) + quote[pos + 1 :])
    text = ("分割" * 40).join(["空", *variants, "尾"])
    best = min(naive(quote, text, True))
    candidates = list(_candidates(quote, text))
    assert {r.distance for r in candidates} == ({best} if best <= len(quote) // 10 else set())
    for match in candidates:
        assert naive(quote, text[match.start : match.end], False)[-1] == best
