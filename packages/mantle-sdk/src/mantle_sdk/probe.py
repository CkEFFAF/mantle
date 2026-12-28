"""Probes: does the idea itself work, apart from whether the score went up (0025 §4).

Five questions that can be asked of any idea. None of them knows a dataset, a model or a class:

``groups``      Is it better where it should help? One score per sample, and the group of each.
``ablate``      Does the model use the new input? The same weights, evaluated with it disturbed.
``confusions``  Does it still mix up the things it was meant to tell apart?
``gradients``   Which loss moves which module, and do they pull against each other?
``measure``     Anything else, as numbers under the name of the probe.

Every number is logged as ``probe/NAME/...``, so it can be expected, compared and drawn like any
metric, and a table is kept beside it. Standard library only; tensors and arrays are taken as they
are. Where nothing is recorded, a probe computes nothing.
"""

from __future__ import annotations

import logging
import math
import random
import re
import statistics
from typing import Any, Callable, Dict, Iterable, List, Mapping, Sequence, Tuple

from ._capture import _number, _plain

_LOG = logging.getLogger("mantle_sdk")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")
HOW = ("shuffle", "zero", "mean")


def _run(name: str) -> Any:
    """The run to log to, or ``None`` where nothing is recorded."""
    from ._run import _Disabled, current

    if not _NAME.fullmatch(name):
        raise ValueError("A probe is named with letters, digits, _ . and -, at most 40")
    run = current()
    return None if isinstance(run, _Disabled) else run


def _keys(labels: Iterable[Any]) -> Dict[Any, str]:
    """A distinct part of a metric key for each label. The table keeps the label itself."""
    from ._run import metric_key

    found: Dict[Any, str] = {}
    for at, label in enumerate(labels):
        text = str(label)
        key = metric_key(text.replace("/", "-"))[:60] if text.isascii() and text.strip() else ""
        found[label] = key if key and key not in found.values() else "g%d" % at
    return found


def _keep(
    run: Any,
    name: str,
    kind: str,
    values: Mapping[str, float],
    columns: Sequence[str],
    rows: List[List[Any]],
    step: "int | None",
    note: str,
) -> None:
    step = max(run._step - 1, 0) if step is None else step
    if values:
        run.log({"probe/%s/%s/%s" % (name, kind, k): v for k, v in values.items()}, step=step)
    payload = {"columns": list(columns), "rows": rows, "meta": {"note": note[:300]}}
    run.log_result("probe/%s/%s" % (name, kind), "table", payload, {"step": step})


def _list(values: Any) -> List[Any]:
    return list(_plain(values))


def groups(
    name: str, score: Any, by: Any, *, step: "int | None" = None, note: str = ""
) -> Dict[Any, float]:
    """The mean ``score`` (a hit as 0/1, an error, anything per sample) in each group.

    ``by`` is a label for each sample, or ``{label: mask}`` when groups overlap::

        mantle.probe.groups("contact", hit, {"touching": gap < 0.02, "near": gap >= 0.02})
    """
    run = _run(name)
    if run is None:
        return {}
    scores = [_number(v) for v in _list(score)]
    if isinstance(by, Mapping):
        masks = [(label, _list(mask)) for label, mask in by.items()]
    else:
        labels = _list(by)
        masks = [(g, [v == g for v in labels]) for g in dict.fromkeys(labels)]
    found: Dict[Any, Tuple["float | None", int]] = {}
    for label, mask in masks:
        if len(mask) != len(scores):
            raise ValueError("Give one group for each score")
        inside = [s for s, m in zip(scores, mask) if m and s is not None]
        found[label] = (statistics.fmean(inside) if inside else None, len(inside))
    keys = _keys(found)
    means = {label: mean for label, (mean, _) in found.items() if mean is not None}
    rows = [[str(label)[:120], mean, n] for label, (mean, n) in found.items()]
    _keep(run, name, "groups", {keys[g]: m for g, m in means.items()},
          ["group", "mean", "n"], rows[:200], step, note)  # fmt: skip
    return means


def disturb(value: Any, how: str = "shuffle", seed: int = 0) -> Any:
    """``value`` with its content taken away and its shape kept, along the first dimension.

    ``shuffle`` gives each sample the value of another one, ``mean`` the average, ``zero`` nothing.
    """
    if how == "shuffle":
        order = list(range(len(value)))
        random.Random(seed).shuffle(order)
        if isinstance(value, (list, tuple)):
            return type(value)(value[i] for i in order)
        return value[order]
    if isinstance(value, (list, tuple)):
        raise TypeError("zero and mean need an array or a tensor")
    if how == "zero":
        return value * 0
    if how == "mean":
        return value * 0 + value.mean(0)
    raise ValueError("how is one of %s" % ", ".join(HOW))


def ablate(
    name: str,
    evaluate: Callable[[Callable[[Any], Any]], Mapping[str, Any]],
    *,
    how: Sequence[str] = ("shuffle",),
    repeats: int = 3,
    lower: Sequence[str] = (),
    step: "int | None" = None,
    note: str = "",
) -> Dict[str, Dict[str, float]]:
    """How much worse the trained model gets without the input the idea adds. No retraining.

    ``evaluate(change)`` runs the evaluation and returns its metrics; it passes the input in
    question through ``change``, which leaves it alone the first time and disturbs it after::

        def evaluate(change):
            return validate(model, loader, edge_hook=lambda f: change(f))
        mantle.probe.ablate("contact", evaluate)

    Logged is the drop, positive when the model relied on the input. A drop near nothing means the
    score did not come from it. ``lower`` names metrics where less is better.
    """
    if isinstance(how, str):
        how = (how,)
    if not how or any(h not in HOW for h in how) or repeats < 1:
        raise ValueError("how is one or more of %s, repeats at least 1" % ", ".join(HOW))
    run = _run(name)
    if run is None:
        return {}
    from ._run import _flatten, metric_key

    calls, small = [0], [0]

    def untouched(value: Any) -> Any:
        return value

    normal = {metric_key(k): v for k, v in _flatten(evaluate(untouched)).items()}
    found: Dict[str, Dict[str, float]] = {}
    logged: Dict[str, float] = {}
    rows: List[List[Any]] = []
    for way in how:
        seen: Dict[str, List[float]] = {}
        for turn in range(repeats if way == "shuffle" else 1):

            def change(value: Any, way: str = way, turn: int = turn) -> Any:
                calls[0] += 1
                small[0] += way == "shuffle" and len(value) < 2
                return disturb(value, way, seed=1000 * turn + calls[0])

            for key, value in _flatten(evaluate(change)).items():
                seen.setdefault(metric_key(key), []).append(value)
        found[way] = {}
        for key, before in normal.items():
            after = seen.get(key)
            if not after:
                continue
            less = key in {metric_key(k) for k in lower} or "loss" in key.lower()
            drops = [(v - before) if less else (before - v) for v in after]
            drop = statistics.fmean(drops)
            spread = statistics.stdev(drops) if len(drops) > 1 else None
            found[way][key] = drop
            logged["%s/%s" % (way, key)] = drop
            rows.append([way, key, before, statistics.fmean(after), drop, spread])
    if not calls[0]:
        raise ValueError("evaluate never used change(), so nothing was disturbed")
    if small[0]:
        _LOG.warning("Probe %s: %d batches of one sample cannot be shuffled", name, small[0])
        left = "%d of %d inputs had one sample and stayed as they were. " % (small[0], calls[0])
        note = left + note
    # ``ablate/`` is left out of the key: probe/contact/shuffle/mR_50 says it all.
    step = max(run._step - 1, 0) if step is None else step
    run.log({"probe/%s/%s" % (name, k): v for k, v in logged.items()}, step=step)
    _keep(run, name, "ablate", {}, ["how", "metric", "normal", "disturbed", "drop", "spread"],
          rows[:200], step, note)  # fmt: skip
    return found


def confusions(
    name: str,
    truth: Any,
    guess: Any,
    pairs: "Sequence[Tuple[Any, Any]] | None" = None,
    *,
    top: int = 12,
    step: "int | None" = None,
    note: str = "",
) -> Dict[Tuple[Any, Any], float]:
    """How often two classes are taken for each other: ``pairs`` that the idea should separate, or
    without them the ``top`` mistakes. For a pair it is the share of its samples called the other
    one; for a mistake the share of the true class::

        mantle.probe.confusions("orient", truth, guess, [("left", "right"), ("front", "behind")])
    """
    run = _run(name)
    if run is None:
        return {}
    right, said = _list(truth), _list(guess)
    if len(right) != len(said):
        raise ValueError("Give one guess for each truth")
    count: Dict[Tuple[Any, Any], int] = {}
    total: Dict[Any, int] = {}
    for a, b in zip(right, said):
        count[a, b] = count.get((a, b), 0) + 1
        total[a] = total.get(a, 0) + 1
    found: Dict[Tuple[Any, Any], float] = {}
    if pairs is None:
        wrong = sorted((k for k in count if k[0] != k[1]), key=lambda k: -count[k])[:top]
        found = {k: count[k] / total[k[0]] for k in wrong}
        rows = [[str(a)[:120], str(b)[:120], found[a, b], count[a, b]] for a, b in wrong]
        _keep(run, name, "mistakes", {}, ["truth", "guess", "share", "n"], rows, step, note)
        return found
    rows = []
    for a, b in pairs:
        n = total.get(a, 0) + total.get(b, 0)
        there, back = count.get((a, b), 0), count.get((b, a), 0)
        if n:
            found[a, b] = (there + back) / n
        rows.append([str(a)[:120], str(b)[:120], found.get((a, b)), there, back, n])
    keys = _keys("%s-%s" % pair for pair in found)
    _keep(run, name, "pairs", {keys["%s-%s" % p]: v for p, v in found.items()},
          ["one", "other", "mixed up", "one as other", "other as one", "n"], rows[:200],
          step, note)  # fmt: skip
    return found


def gradients(
    name: str,
    losses: Mapping[str, Any],
    modules: Mapping[str, Any],
    *,
    step: "int | None" = None,
    note: str = "",
) -> Dict[Tuple[str, str], float]:
    """How much of the gradient in each module comes from each loss, and which other loss it runs
    against. Give the weighted terms of the loss, as they are added up, before ``backward``; one
    batch now and then is enough::

        if it == 0 and epoch % 10 == 0:
            mantle.probe.gradients(
                "main", {"obj": 0.1 * l_obj, "rel": l_rel}, {"encoder": net.enc, "gnn": net.gnn}
            )

    The gradients the training uses are not touched. The copies of one module are held at a time.
    Returns the share for each (module, loss).
    """
    run = _run(name)
    if run is None:
        return {}
    from torch.autograd import grad  # type: ignore[import-not-found,unused-ignore]

    live = {k: v for k, v in losses.items() if getattr(v, "requires_grad", False)}
    found: Dict[Tuple[str, str], float] = {}
    rows: List[List[Any]] = []
    for part, module in modules.items():
        weights = module.parameters() if hasattr(module, "parameters") else module
        weights = [w for w in weights if w.requires_grad]
        if not weights:
            continue
        pulls: Dict[str, List[Any]] = {}
        for loss, value in live.items():
            got = grad(value, weights, retain_graph=True, allow_unused=True)
            if any(g is not None for g in got):
                pulls[loss] = list(got)
        size = {k: math.sqrt(max(_dot(g, g), 0.0)) for k, g in pulls.items()}
        whole = sum(size.values())
        for loss, pull in pulls.items():
            cosines = [
                (_dot(pull, other) / (size[loss] * size[k]), k)
                for k, other in pulls.items()
                if k != loss and size[k] and size[loss]
            ]
            low, against = min(cosines) if cosines else (None, None)
            if whole and math.isfinite(whole):
                found[part, loss] = size[loss] / whole
            rows.append(
                [
                    str(part)[:120],
                    str(loss)[:120],
                    found.get((part, loss)),
                    size[loss],
                    against,
                    low,
                ]
            )
    keys = _keys("%s-%s" % pair for pair in found)
    _keep(run, name, "gradients", {keys["%s-%s" % p]: v for p, v in found.items()},
          ["module", "loss", "pull", "norm", "against", "cosine"], rows[:200], step, note)  # fmt: skip
    return found


def _dot(one: Sequence[Any], other: Sequence[Any]) -> float:
    """The inner product of two gradients, given one tensor per weight and None for unused ones."""
    return sum(float((a * b).sum()) for a, b in zip(one, other) if a is not None and b is not None)


def measure(
    name: str, values: Mapping[str, Any], *, step: "int | None" = None, note: str = ""
) -> None:
    """Any other numbers that say whether the idea works, such as a rate or an agreement."""
    run = _run(name)
    if run is None:
        return
    numbers = {k: _number(v) for k, v in values.items()}
    keys = _keys(numbers)
    good = {keys[k]: v for k, v in numbers.items() if v is not None}
    rows = [[str(k)[:120], v] for k, v in numbers.items()]
    _keep(run, name, "values", good, ["name", "value"], rows[:200], step, note)
