"""The same table handed in twice is recognised by its numbers (0023 §6)."""

from typing import Any

import pytest

from mantle.research.same_baseline import same_baseline, same_numbers

TABLE = {"mR@50": 60.65, "R@50": 82.3, "Acc@1": 55.12, "loss": 1.2}


@pytest.mark.parametrize(
    ("other", "same"),
    [
        ({"mR_50": 60.6533, "r_50": 82.32, "acc_1": 55.1}, True),  # Rounded, spelled differently.
        ({"mR@50": 0.60653, "R@50": 0.8232, "Acc@1": 0.55121}, True),  # As fractions.
        ({"mR@50": 60.65, "R@50": 82.3, "Acc@1": 55.4}, False),
        ({"mR@50": 60.65, "R@50": 82.3}, False),  # Two could be chance.
        ({}, False),
        ("60.65", False),
    ],
)
def test_the_numbers_decide(other: Any, same: bool) -> None:
    assert same_numbers(TABLE, other) is same and same_numbers(other, TABLE) is same


def test_val_and_test_differ_and_one_evaluation_is_one_baseline() -> None:
    one = {"eval_set": "val", "metrics": TABLE}
    assert same_baseline(one, dict(one)) and not same_baseline(one, {**one, "eval_set": "test"})
    run = {"eval_set": "val", "run_id": "r", "metrics": {"a": 1.0}}
    assert same_baseline(run, {**run, "metrics": {"a": 2.0}})
    assert not same_baseline(run, {**run, "run_id": "s"})
