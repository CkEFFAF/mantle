"""What an experiment was expected to do, and whether it did (0025).

An expectation is written before the first run: which metric, which way, compared with what, and
the value it must keep. The judgement is arithmetic. "Not seen" is an answer of its own: a rise
smaller than the metric's usual wobble neither confirms nor refutes anything.
"""

from collections.abc import Mapping
from typing import Any

from mantle.substrate.research_records_protocol import TIERS

ROLES = TIERS
"""Decides · what the idea aims at · tells where a gain comes from · must not get worse."""
NAMES = {"met": "符合", "missed": "不符", "unclear": "看不出", "waiting": "还没有数据"}


def full(key: str, said: Any) -> dict[str, Any]:
    """One expectation as an object. ``"up"`` alone is how they were written before 0025."""
    return {"key": key, **(dict(said) if isinstance(said, Mapping) else {"dir": said})}


def judge(
    wanted: Mapping[str, Any], value: float | None, moved: Mapping[str, Any] | None
) -> dict[str, Any]:
    """``value`` is the metric itself, ``moved`` its graded change against the reference, where
    a positive level is always better. A broken bound counts more than the direction."""
    low, high = wanted.get("min"), wanted.get("max")
    way, states = wanted.get("dir"), list[str]()
    if low is not None or high is not None:
        if value is None:
            states.append("waiting")
        else:
            inside = (low is None or value >= low) and (high is None or value <= high)
            states.append("met" if inside else "missed")
    if way is not None:
        level = moved.get("level") if moved else None
        if level is None:
            states.append("waiting")
        elif way in ("up", "down"):
            good = level if way == "up" else -level
            states.append("met" if good > 0 else "missed" if good < 0 else "unclear")
        elif way == "hold":
            states.append("missed" if level < 0 else "met")
        else:
            states.append("met" if level == 0 else "missed")
    state = next((s for s in ("missed", "waiting", "unclear") if s in states), "met")
    return {**wanted, "value": value, "moved": dict(moved) if moved else None, "state": state}


def verdict(judged: list[dict[str, Any]]) -> str | None:
    """In one word. Nothing is said while no expectation can be judged."""
    states = {row["state"] for row in judged} - {"waiting"}
    if not states:
        return None
    if states == {"met"}:
        return "符合预期"
    if states == {"unclear"}:
        return "看不出变化"
    return "部分符合预期" if "met" in states else "不符合预期"
