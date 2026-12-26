"""Whether training on still helps, read from the validation curve (0024 §4).

Plain arithmetic on the numbers of one metric, for any training and without a model. One bad
evaluation is noise, so the mean of the last few is compared with the best and its neighbour,
in steps this metric usually takes.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .noise import usual_step

type Way = Literal["up", "flat", "down"]

PATIENCE, DROP = 5, 0.0
"""Without a rule of the project: 5 evaluations, and no least drop beyond the metric's own step."""
_AROUND = 3


@dataclass(frozen=True, slots=True)
class Trend:
    way: Way
    """``down``: past its best and falling. ``flat``: long without a better value."""
    best_step: int
    best: float
    since: int
    """Evaluations after the best one."""


def trend(
    points: Iterable[tuple[int, float]],
    *,
    goal: str = "max",
    patience: int = PATIENCE,
    drop: float = DROP,
) -> Trend | None:
    by_step = {step: value for step, value in points if math.isfinite(value)}
    if len(by_step) < 2:
        return None
    steps = sorted(by_step)
    sign = -1.0 if goal == "min" else 1.0
    values = [sign * by_step[step] for step in steps]
    # The first of several equal ones: later ones did not get any better.
    at = max(range(len(values)), key=lambda i: (values[i], -i))
    since = len(values) - 1 - at
    way: Way = "up"
    if since >= patience:
        # With its better neighbour: one lucky evaluation does not make the rest look bad.
        near = [values[at], max(values[max(0, at - 1) : at] + values[at + 1 : at + 2])]
        end = values[max(at + 1, len(values) - _AROUND) :]
        high, low = math.fsum(near) / len(near), math.fsum(end) / len(end)
        before = values[at + 1 : -_AROUND]
        # Half a usual step: a mean of three and a pair wander far less than single evaluations.
        least = max(drop * abs(high), (usual_step([[*zip(steps, values, strict=True)]]) or 0) / 2)
        # Lower but level is a plateau with noise, and a later step may still help.
        falling = not before or math.fsum(before) / len(before) - low > max(
            least / 2, 1e-9 * abs(high)
        )
        if high > low and high - low >= least and falling:
            way = "down"
        elif since >= 2 * patience:
            way = "flat"
    return Trend(way, steps[at], by_step[steps[at]], since)
