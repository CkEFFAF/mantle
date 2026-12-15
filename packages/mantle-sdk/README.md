# mantle-sdk

Log experiments from training scripts to Mantle. Standard library only.

```sh
pip install ./packages/mantle-sdk
export MANTLE_URL=https://mantle.example.com
export MANTLE_TOKEN=mtl_...   # personal access token with experiments.write
```

```python
import mantle_sdk as mantle

mantle.init(project="vision", name="resnet50-lr0.1", config={"lr": 0.1, "batch": 256})
for step, batch in enumerate(loader):
    loss, acc = train_step(batch)
    mantle.log({"train/loss": loss, "train/acc": acc}, step=step)
mantle.summary({"best_acc": best})
mantle.finish()
```

- Nested dicts become `a/b` keys; numpy/torch scalars are accepted; NaN and inf are skipped.
- Points are sent in the background every 2 s (or every 1000 points); outages are retried.
- A failed `finish()` can be retried. Creation is sent once because its response can be lost
  after the server has already created the run.
- An uncaught exception marks the run `failed`; a normal exit marks it `finished`. A run not
  heard from for 10 minutes is shown as `crashed`.
- `with mantle.init(...) as run:` closes the run at the end of the block.
- `MANTLE_MODE=disabled` turns every call into a no-op.

## Import a training log

Jobs that don't call the SDK can still be tracked from the logs they write:

```sh
python -m mantle_sdk import runs/exp7/metrics.jsonl --project 3dssg --config runs/exp7/config.json
python -m mantle_sdk import out/trainer_state.json --project nlp --name bert-ft --follow --pid 4242
```

- Formats: JSON Lines (one object per line), CSV or TSV with a header row, and Hugging Face
  `trainer_state.json`. The format comes from the file name, or `--format`.
- Each record is one step, taken from `step`, `global_step`, `iteration` or `iter` when it is a
  valid nonnegative integer. Omit the step for automatic numbering. Text, timestamps and `_` fields
  are skipped; nested values become `a/b` keys. Unreadable lines are counted and skipped.
- `--follow` keeps reading as the job appends (a half-written last line waits for its end).
  `--pid` stops when that process exits; Ctrl-C also stops. `trainer_state.json` is re-read
  when it changes, and only new entries are logged.
- The run is named after the log's folder unless `--name` is given, and closes as
  `finished` (or `--status`). A failed batch, invalid metric or interrupt exits nonzero.
  Earlier batches may remain stored. Lines and CSV records are limited to 1 MiB and
  trainer state to 64 MiB. `--config` takes a JSON object of hyperparameters.
