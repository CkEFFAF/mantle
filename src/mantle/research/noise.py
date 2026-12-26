"""How much a metric moves between two evaluations when nothing happened (0024 §2).

The same one per cent is a leap for one metric and nothing for another: on real runs the usual
step from one evaluation to the next went from 0.03 % to over 6 % of the value. So a change is
measured in the metric's own steps, taken from the curves themselves.
"""

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence

SETTLED = 0.4
"""The first part of a curve climbs, so its steps say nothing about noise."""
ENOUGH = 5
STEPS = (1.0, 2.0, 3.0, 5.0)
"""From here on a change is slight, notable, large, very large, in usual steps."""


def usual_step(curves: Iterable[Sequence[tuple[int, float]]]) -> float | None:
    """The spread of the difference of two evaluations, robust against single jumps. ``None``
    when there are too few evaluations to say."""
    moves: list[float] = []
    for curve in curves:
        points = sorted((s, v) for s, v in curve if math.isfinite(v))
        if len(points) < 2:
            continue
        first, last = points[0][0], points[-1][0]
        late = [v for s, v in points if s >= first + SETTLED * (last - first)]
        moves += [abs(b - a) for a, b in zip(late, late[1:], strict=False)]
    if len(moves) < ENOUGH:
        return None
    return 1.4826 * statistics.median(moves) or None


def usual_steps(
    runs: Iterable[Mapping[str, Sequence[tuple[int, float]]]],
) -> dict[str, float]:
    """``usual_step`` for every metric these runs report."""
    lines: dict[str, list[Sequence[tuple[int, float]]]] = {}
    for run in runs:
        for key, line in run.items():
            lines.setdefault(key, []).append(line)
    found = {key: usual_step(curves) for key, curves in lines.items()}
    return {key: step for key, step in found.items() if step}


def same_step(
    mine: Iterable[tuple[int, float]], other: Iterable[tuple[int, float]]
) -> dict[str, float | int] | None:
    """Two curves compared only where both were evaluated: a run at epoch 42 says nothing against
    one at epoch 100. From three shared evaluations on it is their average difference after the
    climb, otherwise the last shared one. ``None`` when they share no step."""
    left = {s: v for s, v in mine if math.isfinite(v)}
    right = {s: v for s, v in other if math.isfinite(v)}
    shared = sorted(left.keys() & right.keys())
    if not shared:
        return None
    start = shared[0] + SETTLED * (shared[-1] - shared[0])
    late = [s for s in shared if s >= start]
    steps = late if len(late) >= 3 else shared[-1:]
    moves = [left[s] - right[s] for s in steps]
    return {
        "delta": statistics.fmean(moves),
        "against": statistics.fmean(right[s] for s in steps),
        "from_step": steps[0],
        "to_step": steps[-1],
        "points": len(steps),
        "higher": sum(m > 0 for m in moves),
        "lower": sum(m < 0 for m in moves),
    }
