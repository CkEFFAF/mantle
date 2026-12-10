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
