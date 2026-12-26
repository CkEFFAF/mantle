"""Whether two baselines are the same one, handed in twice (0023 §6).

Bots write down what they find, and find the same table more than once. That is decided by the
numbers, not by a model: the same evaluation, or at least three shared metrics that all agree at
the precision both are written with, as fractions or per cent.
"""

import re
from collections.abc import Mapping

from mantle.core.protocol import JsonObject

ENOUGH = 3
_KEY = re.compile(r"[^a-z0-9]+")


def _plain(metrics: object) -> dict[str, float]:
    found = metrics.items() if isinstance(metrics, Mapping) else ()
    return {
        _KEY.sub("", str(key).lower()): float(value)
        for key, value in found
        if isinstance(value, int | float) and not isinstance(value, bool)
    }


def _places(value: float) -> int:
    text = f"{value:.10f}".rstrip("0")
    return len(text) - text.index(".") - 1


def _equal(one: float, two: float) -> bool:
    places = min(_places(one), _places(two))
    # Half a unit of the last place: 0.6065 and 0.607 are the same number.
    return abs(one - two) <= 0.5 * 10.0**-places + 1e-9


def same_numbers(one: object, two: object) -> bool:
    a, b = _plain(one), _plain(two)
    shared = a.keys() & b.keys()
    if len(shared) < ENOUGH:
        return False
    return any(
        all(_equal(a[key] * up, b[key] * down) for key in shared)
        for up, down in ((1, 1), (100, 1), (1, 100))
    )


def same_baseline(one: JsonObject, two: JsonObject) -> bool:
    """Arguments of two registrations."""
    if one.get("eval_set") != two.get("eval_set"):
        return False
    for key in ("test_eval_id", "run_id"):
        if one.get(key) and str(one[key]) == str(two.get(key)):
            return True
    return same_numbers(one.get("metrics"), two.get("metrics"))
