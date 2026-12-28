"""What ``python -m mantle_sdk guide`` prints: the calls for a training script, on one page."""

from __future__ import annotations

GUIDE = """\
In a training script. Started by Mantle (device.run with `experiment`) it needs no address, token
or project: the records go to the run that was made for it, also when the network is down.

    import mantle_sdk as mantle

    run = mantle.init(
        project="scene-graph",
        config={"lr": 1e-4, "epochs": 100},          # `epochs` gives the progress its total
        goal={"metric": "val/mR@50", "direction": "max"},   # tracked: best value and summary
        required=False,                               # elsewhere the script runs without Mantle
    )
    for epoch in range(100):
        with mantle.phase("train", step=epoch):       # how long it took
            loss = train()
        mantle.log({"train/loss": loss, "epoch": epoch}, step=epoch)
        mantle.evaluated("val", evaluate(), step=epoch)      # metrics val/... and one event
        mantle.parts("val/mAcc", {"chair": (81.2, 340), "lamp": (0.0, 1)}, step=epoch)   # what a
                                                      # mean is made of: (value, samples) of each
        mantle.checkpoint("ckpt/last.pt", step=epoch, kind="last")   # best_val last periodic
    mantle.finish()

What happened, on the timeline of the run and for the rules of the project:
    mantle.stage("warmup_done", step, metrics)      a milestone
    mantle.progress(done, total, unit="epoch")      log() does it for a value called epoch
    mantle.track("val/mR@50", "max")                an event whenever it gets better
    mantle.track("val/mR@50", "max", patience=5, then="ask")   five in a row no better: wake the
                                                    bot (or "alert" the owner); training goes on
    mantle.expect("val/mR@50", at_step=15, ref="parent", margin=-0.5)   checked when it is logged;
                                                    also value=..., ref="baseline:B-01"
    mantle.artifact("out/pred.json", kind="predictions", note="...")
    mantle.resumed(step, "ckpt/ep66.pt")            goes on from a checkpoint
    mantle.note(text) / mantle.event("name", {...}) anything else
    mantle.alert(text, level="info|warn|error")     tells the owner in the chat
    mantle.ask(text)                                wakes the bot that started it, to judge. It
                                                    reads research.read run:ID and decides
    mantle.look_at(40, 55, 70)                      wakes it at these epochs, to judge whether going
                                                    on is worth the GPU. For one queue item without
                                                    touching the script: queue submit --look-at 40,55
    run.log_table / run.log_array / run.capture     tables, matrices, nested results
Errors, NaN and the end are told by themselves.

Whether the idea works, apart from the score. Mark the code that is the idea, and probe it on the
trained model, at the end or every few epochs. The record shows both next to what was expected:
    @mantle.core("adds contact features to the edge")      function, method or class; its source is
    def contact_features(...): ...                         kept with the run. mantle.core(obj, "...")
    mantle.probe.groups("contact", hit, {"touching": a, "near": b})   mean score in each group
    mantle.probe.ablate("contact", evaluate)        the same weights with the new input shuffled.
        evaluate(change) passes that input through change(x) and returns metrics. The drop is
        logged as probe/contact/shuffle/METRIC: near 0 means the gain comes from elsewhere
        (how=("shuffle", "zero", "mean"), lower=("err",) where less is better)
    mantle.probe.confusions("orient", truth, guess, [("left", "right")])   mixed up less often?
    mantle.probe.gradients("main", {"obj": l1, "rel": l2}, {"encoder": net.enc})   before backward:
        which loss moves which module, and which other loss it runs against
    mantle.probe.measure("orient", {"agreement": x})       any other numbers
They know no dataset and no model: groups, inputs and pairs are chosen by the idea.

Stopping with the state saved. When the bot calls device.job with action=stop, the owner presses
stop, or a rule stops the run, the script is asked first and ended a minute later at the latest.
It asks once per epoch, saves and leaves the loop; nothing else is needed on either side:
    for epoch in range(100):
        ...
        if mantle.should_stop():
            save("last.pt"); mantle.checkpoint("last.pt", step=epoch, kind="last")
            mantle.finish("stopped"); break
A script that never calls should_stop() gets mantle.StopRequested from its next log().

Existing code that uses TensorBoard or wandb: after init() call mantle.autolog(), and their
scalars are logged here too. Of a distributed training only rank 0 logs; errors come from all.
Metric names keep letters, digits, _ . / and -; mR@50 becomes mR_50.
When the command clears PYTHONPATH: mantle device sdk install --python /path/to/python, once.
"""

COMMANDS = """\
Experiment SDK of Mantle. Every group prints its commands with --help.

  guide                      calls for a training script, on one page
  install --python PATH      put the SDK into another Python (mantle device sdk install)
  import FILE --run ID       metrics from a file: JSON lines, JSON list, CSV, trainer_state.json
         --step epoch        the field that counts
         "parts/METRIC": {"parts": {"chair": [81.2, 340]}, "total": 12}   what a mean is made of
  machine clone REPO DIR     a working copy of experiment code. Develop on a branch, commit, push;
         then queue submit IDEA/VARIANT --repo REPO --commit HEAD --workdir . --cmd "python ..."
         runs exactly that commit on whichever GPU device has room, with the folders and the
         Python of that device. No copied trees, no paths of a machine in the code
  job run "what it does" --device NAME [--script FILE] -- CMD
         read a log or run an analysis on another device; prints the output. Use this, not the
         experiment queue, for anything that is no experiment. --ram GB when it needs over 2
  job put FILE.. --device NAME --to DIR      job get PATH.. --device NAME --to DIR
  run metrics IDEA/VARIANT.. --key 'val/*'   curves of runs side by side
  run -- CMD                 run a script and report its start, end, errors and stalls
"""


def overview() -> str:
    """Every command. The groups of the project are listed where they are written."""
    from . import _cli

    groups = (_cli.__doc__ or "").split("\n\n")[1:2]
    return COMMANDS + "\nThe project:\n" + "".join(groups).rstrip() + "\n"
