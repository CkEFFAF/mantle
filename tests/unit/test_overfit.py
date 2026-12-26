"""A validation curve that got past its best is told from noise (0024 §1, §4)."""

import pytest

from mantle.research.metric_names import canonical, match, value_of
from mantle.research.overfit import Trend, trend


def curve(*values: float) -> list[tuple[int, float]]:
    return [(4 * i, v) for i, v in enumerate(values)]


@pytest.mark.parametrize(
    ("values", "way", "best", "since"),
    [
        ((0.1, 0.2, 0.3, 0.31, 0.32), "up", 16, 0),
        ((0.1, 0.3, 0.29, 0.31, 0.30, 0.305), "up", 12, 2),  # Too early to say.
        ((0.1, 0.2, 0.30, 0.29, 0.285, 0.28, 0.275, 0.27), "down", 8, 5),
        ((0.1, 0.299, 0.30, 0.2995, 0.2991, 0.2995, 0.2993, 0.2994), "up", 8, 5),  # A plateau.
        ((0.29, 0.30, *([0.2995] * 10)), "flat", 4, 10),
        # One lucky evaluation above a level that holds is not overfitting.
        ((0.280, 0.281, 0.283, 0.281, 0.281, 0.281, 0.281, 0.281), "up", 8, 5),
        ((0.28, 0.30, 0.285, 0.29, 0.286, 0.289, 0.287, 0.288), "up", 4, 6),  # Lower, but level.
        ((0.3, float("nan"), 0.2), "up", 0, 1),
        ((0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0), "up", 0, 6),
    ],
)
def test_the_end_is_compared_with_the_best(
    values: tuple[float, ...], way: str, best: int, since: int
) -> None:
    found = trend(curve(*values))
    assert found and (found.way, found.best_step, found.since) == (way, best, since)


def test_less_can_be_better_and_a_rule_can_be_stricter() -> None:
    loss = curve(1.0, 0.6, 0.5, 0.55, 0.6, 0.65, 0.7, 0.8)
    assert trend(loss, goal="min") == Trend("down", 8, 0.5, 5)
    assert trend(loss, goal="min", patience=6) == Trend("up", 8, 0.5, 5)
    assert trend(loss, goal="min", drop=0.9) == Trend("up", 8, 0.5, 5)
    assert trend(curve(0.3)) is None and trend([]) is None


def test_names_of_one_metric_are_found() -> None:
    written = ("val/mRecall_at_50_triplet", "mRecall@50 triplet", "mRecall@50_triplet")
    assert len({canonical(name) for name in written}) == 1
    assert canonical("train/loss") != canonical("val/loss") == canonical("loss")
    assert canonical("val/format_3") == "format3"
    metrics = {"mRecall@50 triplet": 27.5, "mRecall@20 triplet": 22.0}
    assert value_of(metrics, "val/mRecall_at_50_triplet") == 27.5
    assert value_of(metrics, "val/mRecall_at_100_triplet") is None
    assert match("loss", ["val/loss", "valid/loss"]) is None  # Two of that name: nobody guesses.
    assert match("val/loss", ["val/loss", "loss"]) == "val/loss"
