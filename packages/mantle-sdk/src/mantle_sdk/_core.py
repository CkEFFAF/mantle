"""The code that is the idea, kept with the run (0025 §3).

A commit says which version ran, not which twenty lines matter, and a dirty tree not even that. So
the training code marks them, and what is kept is the source that runs.
"""

from __future__ import annotations

import inspect
import logging
import os
from typing import Any, Dict, List

_LOG = logging.getLogger("mantle_sdk")
MAX_LINES = 400
_pieces: Dict[str, List[List[Any]]] = {}


def core(target: Any = "", what: str = "", *, name: str = "") -> Any:
    """Mark a function, method or class as the core of the idea, with what it does in a line::

        @mantle.core("Adds the contact features to the edge")
        def contact_features(...): ...

        mantle.core(model.edge_gate, "Gates messages by orientation")

    It may stand before ``init``. The object is returned as it is.
    """
    if isinstance(target, str):

        def mark(found: Any) -> Any:
            return core(found, target, name=name)

        return mark
    thing = target if hasattr(target, "__qualname__") else type(target)
    label = (name or getattr(thing, "__qualname__", "code"))[:120]
    try:
        lines, first = inspect.getsourcelines(thing)
        file = inspect.getsourcefile(thing) or ""
    except (OSError, TypeError):
        _LOG.warning("The source of %s cannot be read", label)
        return target
    near = os.path.relpath(file) if file and os.path.splitdrive(file)[0] == (
        os.path.splitdrive(os.getcwd())[0]
    ) else file  # fmt: skip
    place = (file if near.startswith("..") else near).replace(os.sep, "/")[-500:]
    _pieces[label] = [
        [label, what[:300], place, first + at, line.rstrip("\r\n")[:2000]]
        for at, line in enumerate(lines[:MAX_LINES])
    ]
    from . import _run

    if _run.run is not None and _run.run.status == "running":
        send(_run.run)
    return target


def send(run: Any) -> None:
    """All marked pieces in one table; a later one replaces it."""
    if _pieces and getattr(run, "events", None) is not None:
        rows = [row for piece in _pieces.values() for row in piece][:10_000]
        columns = ["name", "what", "file", "line", "text"]
        run.log_result("core/code", "table", {"columns": columns, "rows": rows})
