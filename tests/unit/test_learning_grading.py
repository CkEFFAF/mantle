"""Server-side grading for every question type (m31 §4.12.1; L-11)."""

import pytest

from mantle.learning.grading import check_question, grade, score
from mantle.substrate.learning_protocol import InvalidLearning


def test_each_type_grades_as_specified() -> None:
    assert grade("single", {"q": "?", "options": ["a", "b"]}, {"index": 1}, {"index": 1}).part == 1
    multi = grade(
        "multi", {"q": "?", "options": list("abcd")}, {"indices": [0, 1, 2]}, {"indices": [0, 1, 3]}
    )
    assert multi.part == pytest.approx(1 / 3) and "漏了 1 个" in multi.feedback
    hot = grade(
        "hot", {"q": "?", "selectable": ["p1", "p2", "p3"]}, {"ids": ["p1", "p2"]}, {"ids": ["p1"]}
    )
    assert hot.part == 0.5
    blank = grade(
        "blank",
        {"q": "?", "text": "{{0}} 和 {{1}}"},
        [{"num": 1170, "tol": 0.05}, {"accept": ["叶子"]}],
        {"values": ["1200", "根"]},
    )
    assert blank.part == 0.5 and blank.feedback == "第 2 空不对"
    assert (
        grade(
            "order", {"q": "?", "items": list("abc")}, {"order": [0, 1, 2]}, {"order": [0, 1, 2]}
        ).part
        == 1
    )
    assert grade(
        "order", {"q": "?", "items": list("abc")}, {"order": [0, 1, 2]}, {"order": [0, 2, 1]}
    ).part == pytest.approx(0.2)
    assert (
        grade(
            "match",
            {"q": "?", "left": ["x", "y"], "right": ["1", "2"]},
            {"pairs": {"0": 1, "1": 0}},
            {"pairs": {"0": 1, "1": 1}},
        ).part
        == 0.5
    )
    grid = grade(
        "grid",
        {"q": "?", "rows": ["r1", "r2"], "cols": [["c", ["是", "否"]]]},
        {"cells": [[0], [1]]},
        {"cells": {"0:0": 0, "1:0": 0}},
    )
    assert grid.part == 0.5
    tf = grade(
        "tf",
        {"q": "?", "statement": "s", "reasons": ["r0", "r1"]},
        {"value": False, "reason": 1},
        {"value": False, "reason": 0},
    )
    assert tf.part == 0.5 and tf.feedback == "判断对了，理由不对"
    assert grade("crash", {"q": "?", "steps": ["a", "b"]}, {"gap": 1}, {"gap": 2}).part == 0
    short = grade(
        "short",
        {
            "q": "?",
            "points": [
                {"label": "有序", "rubric": ["有序"]},
                {"label": "IO", "rubric": ["磁盘", "IO"]},
            ],
        },
        None,
        {"text": "叶子有序"},
    )
    assert (
        short.part == 0.5
        and short.points
        and short.points[0]["hit"]
        and "关键词辅助" in short.feedback
    )
    case_body = {
        "q": "?",
        "scenario": "s",
        "subs": [
            {"type": "single", "q": "a", "options": ["x", "y"]},
            {"type": "tf", "q": "b", "statement": "s"},
        ],
    }
    assert (
        grade(
            "case",
            case_body,
            [{"index": 0}, {"value": True}],
            {"sub_idx": 1, "response": {"value": True}},
        ).part
        == 1
    )
    assert (
        score(1.0, 2) == pytest.approx(0.7)
        and score(0.1, 1) == 0
        and score(1.0, 0, gave_up=True) == 0
    )


def test_questions_are_checked_before_storing() -> None:
    check_question("single", {"q": "?", "options": ["a", "b"]}, {"index": 0})
    for kind, body, answer in (
        ("video", {"q": "?"}, None),
        ("single", {"q": "", "options": ["a", "b"]}, {"index": 0}),
        ("single", {"q": "?", "options": ["a", "b"]}, {"index": 5}),
        ("blank", {"q": "?", "text": "没有空"}, [{"num": 1}]),
        ("order", {"q": "?", "items": ["a", "b"]}, {"order": [0, 0]}),
        (
            "case",
            {
                "q": "?",
                "scenario": "s",
                "subs": [{"type": "case", "q": "x"}, {"type": "case", "q": "y"}],
            },
            [{}, {}],
        ),
    ):
        with pytest.raises(InvalidLearning):
            check_question(kind, body, answer)
