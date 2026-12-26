"""One name for a metric that is written in several ways (0024 §1).

A training logs ``val/mRecall_at_50_triplet``, a paper's table says ``mRecall@50 triplet``. Both
are the same number on the same evaluation set, and a table that lists them as two columns
compares nothing. Whether two names are one is decided by their letters only.
"""

import re
from collections.abc import Iterable, Mapping

from pydantic import JsonValue

_SET = re.compile(r"^(val|valid|validation|eval|dev|test)[/._ :-]+", re.IGNORECASE)
_AT = re.compile(r"(?<![a-z])at(?=[ _-]?\d)", re.IGNORECASE)
_REST = re.compile(r"[^a-z0-9]+")


def canonical(key: str) -> str:
    """``val/mRecall_at_50_triplet`` and ``mRecall@50 triplet`` give the same text. The part
    before the first slash stays when it is not an evaluation set: ``train/loss`` is not
    ``val/loss``."""
    return _REST.sub("", _AT.sub("", _SET.sub("", key.strip())).lower())


def match(key: str, known: Iterable[str]) -> str | None:
    """The one of ``known`` that means ``key``: the same text, else the only one of that name."""
    names = list(known)
    if key in names:
        return key
    wanted = canonical(key)
    found = [name for name in names if wanted and canonical(name) == wanted]
    return found[0] if len(found) == 1 else None


def value_of(metrics: Mapping[str, JsonValue], key: str) -> JsonValue:
    """What a baseline says about ``key``, however it wrote the name."""
    found = match(key, metrics)
    return None if found is None else metrics[found]
