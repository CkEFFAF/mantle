"""How much a metric moves between two evaluations when nothing happened (0024 §2).

The same one per cent is a leap for one metric and nothing for another: on real runs the usual
step from one evaluation to the next went from 0.03 % to over 6 % of the value. So a change is
measured in the metric's own steps, taken from the curves themselves.
"""

import math
import statistics
from collections.abc import Iterable, Sequence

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
