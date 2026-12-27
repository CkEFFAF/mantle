"""Log experiments from a training script to Mantle.

    import mantle_sdk as mantle

    mantle.init(project="vision", name="resnet50-lr0.1", config={"lr": 0.1})
    for step in range(1000):
        ...
        mantle.log({"train/loss": loss, "train/acc": acc}, step=step)
    mantle.finish()

``MANTLE_URL`` and ``MANTLE_TOKEN`` (a personal access token with ``experiments.write``)
configure the server. ``MANTLE_MODE=disabled`` turns every call into a no-op. Points are
sent in the background; an uncaught exception marks the run ``failed`` and a normal exit
marks it ``finished``. In a training that Mantle started neither is needed.
"""

from __future__ import annotations

from . import _client as research
from . import probe
from ._capture import autolog, evaluate
from ._client import QueueChanged, StopRequested, TestEvalRejected, VariantNotFound, connect
from ._core import core
from ._run import (
    MantleError,
    Run,
    alert,
    artifact,
    ask,
    checkpoint,
    current,
    evaluated,
    event,
    expect,
    finish,
    init,
    log,
    look_at,
    note,
    parts,
    phase,
    progress,
    resumed,
    should_stop,
    stage,
    summary,
    track,
)
from ._testeval import test_eval

__all__ = [
    "MantleError",
    "QueueChanged",
    "Run",
    "StopRequested",
    "TestEvalRejected",
    "VariantNotFound",
    "alert",
    "artifact",
    "ask",
    "autolog",
    "checkpoint",
    "connect",
    "core",
    "current",
    "evaluate",
    "evaluated",
    "event",
    "expect",
    "finish",
    "init",
    "log",
    "look_at",
    "note",
    "parts",
    "phase",
    "probe",
    "progress",
    "research",
    "resumed",
    "should_stop",
    "stage",
    "summary",
    "test_eval",
    "track",
]
__version__ = "0.4.0"
