"""Every metric has its own ruler: what it usually moves between two evaluations (0024 §2)."""

import pytest

from mantle.research.noise import usual_step
from mantle.research.records import grade


def line(*values: float) -> list[tuple[int, float]]:
    return [(i, v) for i, v in enumerate(values)]


def test_the_climb_and_a_single_jump_do_not_count() -> None:
    calm = line(1, 20, 40, 60, 60.1, 60.0, 60.1, 60.0, 60.1, 60.0)
    assert usual_step([calm]) == pytest.approx(0.14826)
    assert usual_step([[*calm, (10, 50.0)]]) == pytest.approx(0.14826)
    assert usual_step([line(1, 2, 3)]) is None and usual_step([]) is None
    short = line(1, 2, 3, 4, 5, 6)
    assert usual_step([short]) is None and usual_step([short, short]) == 1.4826
    assert usual_step([line(*[5.0] * 12)]) is None  # It never moves, so nothing can be said.


@pytest.mark.parametrize(
    ("delta", "usual", "code"),
    [
        (0.45, 1.2, "flat"),  # 0.7 %, but this metric wobbles by more than that.
        (0.45, 0.1, "up3"),
        (-0.45, 0.03, "down4"),
        (0.45, None, "up1"),  # Too few evaluations: relative, as before.
    ],
)
def test_the_same_change_weighs_differently(delta: float, usual: float | None, code: str) -> None:
    assert grade(delta, 66.9, {"key": "m"}, usual)["code"] == code


def test_a_ruler_of_the_project_goes_first() -> None:
    rule = {"grades": {"mode": "absolute", "steps": [0.1, 0.2, 0.3, 0.4]}}
    assert grade(0.45, 66.9, {"key": "m", **rule}, 1.2)["code"] == "up4"
