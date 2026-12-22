"""Board marks are drawn from data a model wrote, so every argument is checked (m31a §4)."""

from typing import Any

import pytest

from mantle.learning.visuals import check_beats
from mantle.substrate.learning_protocol import InvalidLearning


def test_every_mark_in_the_contract_is_accepted() -> None:
    marks: list[Any] = [
        ["t", 40, 60, "1 3 5", "hi"],
        ["l", 40, 75, 370, 75],
        ["a", 205, 50, 205, 85],
        ["b", 40, 140, 250, 40, "page"],
        ["b", 40, 200, 250, 40],
        ["r", 430, 60, 12],
        ["k", 40, 250, [10, "20"]],
        ["g", 300, 200, 2, 2, 24],
    ]
    beats = check_beats([[0, 4, "first", marks], [4, 4.5, "then", [["f", 0, 1, 1, "o"]]]])
    assert len(beats) == 2


@pytest.mark.parametrize(
    "mark",
    [
        ["t", 40, 60, ""],
        ["t", 40, 60, 7],
        ["t", "40", 60, "x"],
        ["l", 1, 2, 3],
        ["a", 0, 0, 0, 9000],
        ["b", 0, 0, True, 5],
        ["r", 5, 5, 0],
        ["k", 0, 0, []],
        ["k", 0, 0, [["nested"]]],
        ["g", 0, 0, 99, 2, 10],
        ["f", 0, 0, 0, "hi"],
        ["unknown", 1],
        [["t"], 1],
        [],
        "t",
    ],
)
def test_malformed_marks_are_refused(mark: Any) -> None:
    with pytest.raises(InvalidLearning):
        check_beats([[0, 4, "say", [mark]]])


@pytest.mark.parametrize("cell", [[0, 2, 0, "hi"], [0, 0, 0, "url(#x)"], [1, 0, 0, "hi"]])
def test_a_filled_cell_must_exist(cell: list[Any]) -> None:
    with pytest.raises(InvalidLearning):
        check_beats([[0, 4, "say", [["g", 0, 0, 2, 2, 10], ["f", *cell]]]])
