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
marks it ``finished``.
"""

from . import _client as research
from ._capture import autolog, evaluate
from ._client import QueueChanged, StopRequested, TestEvalRejected, VariantNotFound, connect
from ._run import MantleError, Run, current, finish, init, log, summary
from ._testeval import test_eval

__all__ = [
    "MantleError",
    "QueueChanged",
    "Run",
    "StopRequested",
    "TestEvalRejected",
    "VariantNotFound",
    "autolog",
    "evaluate",
    "connect",
    "current",
    "finish",
    "init",
    "log",
    "research",
    "summary",
    "test_eval",
]
__version__ = "0.3.0"
