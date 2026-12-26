"""Every metric has its own ruler: what it usually moves between two evaluations (0024 §2)."""

from types import SimpleNamespace

import pytest

from mantle.research.noise import same_step, usual_step
from mantle.research.records import _deltas, analyse, grade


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


def test_runs_are_compared_only_where_both_were_evaluated() -> None:
    parent = [(10, 60.0), (20, 65.0), (42, 67.0), (100, 65.0)]
    # Ahead of the parent's last epoch, level with it at the epoch both have.
    early = same_step([(10, 60.5), (42, 67.25)], parent)
    assert early is not None and early["to_step"] == 42 and early["points"] == 1
    assert early["delta"] == pytest.approx(0.25)
    longer = same_step([(10, 0.0), (40, 2.0), (50, 3.0), (60, 1.0)], [(s, 1.0) for s in range(99)])
    assert longer == {
        "delta": 1.0,
        "against": 1.0,
        "from_step": 40,
        "to_step": 60,
        "points": 3,
        "higher": 2,
        "lower": 0,
    }
    assert same_step([(1, 1.0)], [(2, 1.0)]) is None and same_step([(1, float("nan"))], []) is None


@pytest.mark.parametrize(("goal", "delta"), [("max", -0.5), ("min", 0.5)])
def test_the_record_does_not_compare_different_epochs(goal: str, delta: float) -> None:
    metric = {"key": "val/m", "goal": goal}
    rows = [
        (SimpleNamespace(id="p", parent_id=None), 0),
        (SimpleNamespace(id="c", parent_id="p"), 1),
    ]
    values = {("p", "val/m"): 60.0, ("c", "val/m"): 66.5}
    curves = {
        "p": {"val/m": [(40, 67.0), (42, 67.0), (44, 67.0), (100, 60.0)]},
        "c": {"val/m": [(40, 66.5), (42, 66.5), (44, 66.5)]},
    }
    found = _deltas(rows, [metric], values, [], {}, curves)["c"]["val/m"]["parent"]  # type: ignore[arg-type]
    assert found["delta"] == delta and found["to_step"] == 44
    text = analyse(None, "p", {"val/m": {"parent": found}}, [metric], {}, {})["lines"][0]  # type: ignore[arg-type]
    assert "44 步" in text
    apart = {"p": curves["p"], "c": {"val/m": [(7, 66.5)]}}
    assert _deltas(rows, [metric], values, [], {}, apart) == {}  # type: ignore[arg-type]
    old = _deltas(rows, [metric], values, [], {})["c"]["val/m"]["parent"]  # type: ignore[arg-type]
    assert abs(old["delta"]) == 6.5
