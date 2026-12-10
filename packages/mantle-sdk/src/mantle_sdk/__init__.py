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

from ._run import MantleError, Run, current, finish, init, log, summary

__all__ = ["MantleError", "Run", "current", "finish", "init", "log", "summary"]
__version__ = "0.1.0"
