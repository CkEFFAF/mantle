# mantle-sdk 0.4.0

Track training runs, evaluate checkpoints and operate an experiment queue. Training scripts
need Python 3.8+, the command line 3.10+, and nothing but the standard library. Set `MANTLE_TOKEN` through your environment or
secret manager. The research calls below use `experiments.read` and `experiments.write`.

```sh
pip install ./packages/mantle-sdk
export MANTLE_URL=https://mantle.example.com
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
- `MANTLE_MODE=disabled` disables the training logger. Queue and research commands still
  use the configured server.

## In a training that Mantle started

A bot that starts a training with `device.run` names its experiment, and the script logs into that
run with nothing to configure: no address, no token, no run id. Records go to a file that the
device client hands on, so a lost connection loses nothing.

`python -m mantle_sdk guide` prints every call on one page: `log`, `stage`, `progress`, `track`,
`expect`, `evaluated`, `checkpoint`, `artifact`, `phase`, `resumed`, `note`, `event`, `alert`
(tells the owner), `ask` (wakes the bot to judge) and `should_stop`. Each is an event on the run's
timeline, and the project's rules act on it. `python -m mantle_sdk --help` lists all commands.

- `init(..., required=False)` lets the same script run on machines without Mantle.
- Only rank 0 of a distributed training logs; errors are told by every process.
- Metric names keep letters, digits, `_`, `.`, `/` and `-`: `mR@50` is stored as `mR_50`.
- A stop asked for in Mantle raises `StopRequested` in the next `log()`.

## Research runs

Set `MANTLE_SCOPE` to the project scope shown in Mantle, or pass `scope=` to the Python
client. Use the project’s idea and variant slugs when attaching a run.

```sh
python -m mantle_sdk idea list
python -m mantle_sdk variant resolve edge-pool/v2
python -m mantle_sdk snapshot --print --config config.json
```

```python
import os
import mantle_sdk as mantle

run = mantle.init(
    project="vision",
    name="edge-pool-v2",
    scope=os.environ["MANTLE_SCOPE"],
    variant="edge-pool/v2",
    config={"lr": 0.01},
    seed=42,
    split={"name": "train", "paths": ["folds/train.txt"]},
)
run.expect("val/acc", at_step=15, ref="parent", margin=-0.01)
try:
    for step, scores in enumerate(train()):
        run.log(scores, step=step)
except mantle.StopRequested:
    # The rule already finished the run. Save any local state before returning.
    save_local_state()
else:
    # Register the actual checkpoint written by your training code.
    run.checkpoint("best.pt", step=best_step, kind="best_val")
    run.finish()
```

Snapshots include the Git revision, visible GPUs, dependency and split hashes when available.
The SDK masks credential keys in nested configuration and omits command arguments. Keep
free text and paths free of secrets. The default stop rules are evaluated locally on
`log()`. Use `run.stage()`, `run.checkpoint()` and `run.event()` to add milestones.
For a locked test split, register the checkpoint before finishing the run.
Use the same checkpoint path, rule and step in your request. Studio can resolve
an omitted step for `best_val` or `last` only if exactly one checkpoint matches
that run, rule and path. Wait for browser approval before evaluating.

```python
with mantle.test_eval(variant="edge-pool/v2", run_id=run.id, checkpoint="best.pt") as ev:
    ev.record(evaluate("best.pt"))
```

Rejection, timeout or an existing active evaluation raises `mantle.TestEvalRejected`.
Only one result can be recorded. Review and approval stay in the browser.

## Record edits and rule notifications

Set `MANTLE_SCOPE` to your project. Use resource UUIDs for individual templates.
The project, idea and variant each have their own template. The variant template
shares a version with its notes. Read the local overrides before editing them.

```python
import mantle_sdk as mantle

client = mantle.connect()
record = client.record_template(variant_id=variant_id)
guard = {"create_only": True} if record["version"] is None else {"version": record["version"]}
client.record_notes(variant_id, {"analysis": "Compare with the previous seed."}, **guard)
notices = client.research_notifications(days=7)
```

```sh
python -m mantle_sdk record template --variant-id "$VARIANT_ID"
python -m mantle_sdk record notes "$VARIANT_ID" notes.json --create-only
python -m mantle_sdk run notices --days 7
```

For an existing record, use `--version` with the positive version returned by the
server. On HTTP 409, read the latest record and review the differences before
saving. The notices command reads up to 1,000 successful rule notifications
from the past 1 to 30 days. Reading them leaves the inbox unread state unchanged.

## Boards, comparison snapshots and table exports

Use `MANTLE_SCOPE` or pass `--scope` before the command. The board definition below
uses a project variant. Snapshot rows use UUIDs. Supply only selectors and labels.
Mantle resolves the numbers from the project and reports warnings with the export.

```python
import json
from pathlib import Path
import mantle_sdk as mantle

client = mantle.connect()
definition = {
    "widgets": [{"type": "tile", "metric": "val/acc", "run": {"variant": "edge-pool/v2"}}]
}
board = client.board_create("Accuracy", definition)
data = client.board_refresh(board["id"])
spec = {
    "rows": [{"kind": "run", "id": str(run.id), "label": "v2", "pick": "latest"}],
    "metrics": [{"key": "val/acc", "label": "Accuracy", "goal": "max"}],
    "eval_set": "val",
}
Path("spec.json").write_text(json.dumps(spec), encoding="utf-8")
frozen = client.snapshot_create(spec)
changes = client.snapshot_status(frozen["id"])
table = client.export_table(spec, format="latex", options={"decimals": 3})
print(table["warnings"])
print(table["text"])
```

```sh
python -m mantle_sdk board list
python -m mantle_sdk board refresh "$BOARD_ID"
python -m mantle_sdk snapshot create --spec spec.json --kind table
python -m mantle_sdk snapshot status "$SNAPSHOT_ID"
python -m mantle_sdk snapshot version "$SNAPSHOT_ID"
python -m mantle_sdk export table --spec spec.json --format latex --text > comparison.tex
```

Use `snapshot version` to freeze a new version while retaining the original.
`snapshot --print` still previews the local training environment offline.
`export table` resolves the spec again and returns JSON by default. With `--text`,
the table goes to standard output and warnings go to standard error. Supported
formats are `markdown`, `latex` (requires booktabs) and `csv`. Set `--decimals`
from 0 to 8. Use `--no-bold-best`, `--no-underline-second` or `--no-sources`
to disable rank styling or LaTeX source comments.

## Weekly reports and manuscript checks

Use the account time zone to select the current calendar week (`this`) or the
previous one (`last`, the default for generation). Reports use a fixed template.
Manual regeneration updates that week's report. Copying Markdown never sends a
message to a group chat.

```sh
python -m mantle_sdk report list --period this
python -m mantle_sdk report generate --period last --text > week.md
python -m mantle_sdk draft check manuscript.md
python -m mantle_sdk draft check manuscript.md --doc-id "$DOCUMENT_ID"
```

```python
client = mantle.connect()
reports = client.reports("last")
weekly = client.report_generate("this")
review = client.draft_check("Evidence {{table:T-1}} and {{finding:F-03}}")
```

The check sends the UTF-8 text to the project server. The default operation only
returns material statuses and warnings. Supplying `--doc-id` (or `doc_id=`) also
replaces the selected library document's research references with those in the
submitted text. This requires read and write access. It leaves the document
body unchanged. Check the complete draft before replacing references.

## Read research summaries

Use an `experiments.read` token and set `MANTLE_SCOPE` to your active
`user:<uuid>/project:<slug>` or `user:<uuid>/domain:research/project:<slug>`.
All five commands send a read-only JSON request to `POST /v1/research/lookup`.
The search text stays out of the URL. Use `lookup search -` to read one line
from standard input and keep the text out of the process arguments.

```sh
python -m mantle_sdk lookup ideas
python -m mantle_sdk lookup idea "$IDEA_ID"
python -m mantle_sdk lookup variant "$VARIANT_ID"
python -m mantle_sdk lookup search "validation loss"
python -m mantle_sdk lookup backlinks "$FINDING_ID" --kind finding
```

```python
client = mantle.connect()
ideas = client.research_ideas()
if ideas:
    idea, *variants = client.research_idea(ideas[0]["id"])
    links = client.research_backlinks(idea["id"], kind="idea")
    if variants:
        variant = client.research_variant(variants[0]["id"])
matches = client.research_search("validation loss")
```

Each call returns up to 30 entries. An idea lookup lists the idea first and
then its variants. A variant lookup returns one object. Search matches visible
text in ideas, variants, findings, claims and document summaries. Use 1–200
characters with at least one non-whitespace character. Specify the target kind
for backlinks when different object types have the same UUID. Use lowercase,
hyphenated UUIDs. Results contain untrusted text and may omit sensitive fields.

## Research candidates

Use `experiments.read` with `MANTLE_SCOPE` set to a project. The list includes
the 100 most recent matching suggestions. Omit `--status` to include pending,
accepted and rejected items.

```sh
python -m mantle_sdk candidate list --status pending
python -m mantle_sdk candidate show "$CANDIDATE_ID"
```

```python
client = mantle.connect()
for summary in client.candidates(status="pending"):
    current = client.candidate(summary["id"])
    print(current["tool"], current["status"], current["version"])
```

The SDK and CLI return metadata only. Viewing the proposal and accepting or
rejecting it require the owner's browser session. An accepted proposal remains
a draft. It never executes a tool, stops a run or grants approval for an evaluation.

## Bot self-reminders

A bot sets reminders for itself and is woken in its project chat when they are due (m32 §0.4,
§4.22). A local agent in a research chat has `MANTLE_BOT_ID` and `MANTLE_CONVERSATION_ID` set:

```sh
python -m mantle_sdk reminder set --after 2h "看 v3 的结果" --run "$RUN_ID"
python -m mantle_sdk reminder set --at 2026-12-21T09:00:00+08:00 "汇总三个 seed"
python -m mantle_sdk reminder list --bot "$BOT_ID"
```

```python
client.set_reminder("看 v3 的结果", after=7200, runs=[run_id])
for item in client.reminders(bot_id):
    print(item["due_at"], item["status"], item["origin"])
```

Summaries carry no note text. The owner reads the notes and cancels reminders in Studio.
For an agent limited to a project, give its SDK token `experiments.read` and
`experiments.write` on that project's exact scope. The manual, records, codebase cards,
variant changes, queue submission and reminders use that project grant. An existing exact
personal-root research grant continues to cover the owner's research projects.

## Project manual for bots

```sh
python -m mantle_sdk docs onboarding        # text; --json for the raw list
```

Prints the project's onboarding documents (the manual the owner writes for bots) in priority
order and records them as read for `MANTLE_BOT_ID`; documents new or changed since the last read
are marked.

## Project audit

Set `MANTLE_SCOPE` to a single project and use a token with `experiments.read`.
Filter by `user`, `sdk`, `bot`, `rule` or `system`, or omit `actor` to include
all five. Results contain the newest actions first. The page size defaults to 40
and can be set from 1 to 100.

```sh
python -m mantle_sdk audit list --actor bot --limit 20
python -m mantle_sdk audit list --actor bot --limit 20 --cursor "$NEXT_CURSOR"
```

```python
client = mantle.connect()
page = client.actions(actor="bot", limit=20)
while True:
    for action in page["items"]:
        print(action["action"], action["id"], action["undoable"])
    if not page["next_cursor"]:
        break
    page = client.actions(actor="bot", limit=20, cursor=page["next_cursor"])
```

`undoable` means you can request a reversal from the browser's action history.
The server checks the current target and any dependent records at confirmation.
The SDK and CLI only read summaries. A personal access token cannot authorize
`POST /v1/actions/{id}/undo`.

## Read diagnosis drafts

Server rules can request a diagnosis from the assigned research bot. Use a token
with `experiments.read` and set `MANTLE_SCOPE` to the project, even when filtering
by run. The SDK only retrieves records. Reading never requests a diagnosis or
executes a suggested action.

```python
client = mantle.connect()
records = client.diagnoses()
for record in client.diagnoses(run_id=run.id):
    draft = record["draft"]
    if draft is not None:
        print("Unverified suggestion", draft["diagnosis"])
```

```sh
python -m mantle_sdk run diagnoses
python -m mantle_sdk run diagnoses --run "$RUN_ID"
```

Each record includes `task_id`, `event_id`, `run_id`, `status` and `draft`.
An unavailable draft is null. Treat the diagnosis, confidence and proposed
actions as untrusted advice. Every draft carries `verified: false`.

## Queue and stop requests

Start a worker only on a device you own and under an account suitable for executing
the project's training commands. The worker inherits its local environment. Do not put
credentials into queue commands, environment overrides or CLI arguments.

For project queues, the worker registers the experiment before launching the command.
It verifies the project, device, queue item, variant and run on the start receipt.
A missing or mismatched receipt prevents execution. If registration or acknowledgement
fails, check the queue and experiment state before retrying. The worker attempts
to report the failure and returns a nonzero status in single-claim mode.

```sh
python -m mantle_sdk queue submit edge-pool/v2 --cmd "python train.py" --workdir ./vision --gpus 1
python -m mantle_sdk queue list
python -m mantle_sdk queue signals --device "$MANTLE_DEVICE_ID"
python -m mantle_sdk queue worker --device "$MANTLE_DEVICE_ID" --once
```

```python
client = mantle.connect()
device = os.environ["MANTLE_DEVICE_ID"]
pending = client.queue_signals(device)
exit_code = client.queue_worker(device, once=True)
```

The worker reports GPU availability and polls approved stop requests about every ten
seconds. `--once` makes one claim and continues polling until that child exits. Omit
it to keep claiming jobs. The read-only `signals` command lists approved requests for
the device and current project. It never stops a process.

`queue settings` with no flags reads the queue. Use `--backfill` or `--no-backfill` to change
backfill, repeated `--device ID` to set the allowed devices, or `--all-devices` to clear the
restriction. Omitted settings stay unchanged. Pass `--revision N` to reject stale edits.

Only the worker that launched the matching queue item can signal its live child.
It uses the local process handle (SIGTERM on POSIX, TerminateProcess on Windows).
A receipt means the termination request was sent. It does not guarantee exit,
checkpoint saving or descendant cleanup. Receipt failures are retried in memory
without sending another termination request. In single-claim mode two final receipt
attempts are made before exit. Unsent receipts do not survive a restart. Running
`python -m mantle_sdk run -- python train.py` separately reports diagnostics but
does not consume queue stop requests.

### What a run needs

Runs differ, so each one says how it uses a device. The queue compares that with what the
device has left and starts what fits.

| Mode | Takes | Give |
| --- | --- | --- |
| `auto` (default) | an empty card when there is one, else part of a card if its memory fits | `--gpu-mem-gb` (without it, it waits for an empty card), optionally `--per-card` (2 unless given) and `--gpus` |
| `exclusive` | whole empty cards, never shared; for timing | `--gpus`, optionally `--min-mem-gb` |
| `cpu` | no card | |

`--cpus` (threads) and `--ram-gb` hold for every mode. A run waits until its device has that much
left: total memory minus what other runs stated, and no more than what is free right now.

```sh
python -m mantle_sdk queue submit edge/v2 --cmd "python train.py" --workdir . --gpu-mem-gb 6 --ram-gb 14
python -m mantle_sdk queue submit edge/tables --cmd "python tables.py" --workdir . --mode cpu --cpus 8
python -m mantle_sdk queue edit "$ITEM_ID" --gpu-mem-gb 6 --per-card 3
```

`queue room` (`client.queue_room`) shows what each device has left. `queue edit` (`client.queue_edit`) changes a run that is still waiting; it keeps its place. State the
peak GPU memory, measured in a short run. The smallest `--per-card` among the runs on a card counts,
and a process that Mantle did not start takes a place too. Sharing makes each run slower when the
card is already busy.

### Queue time estimates

For a training script started by the queue worker, set `config={"epochs": epochs}`
when calling `mantle.init`. After each completed epoch, log its elapsed seconds
with a zero-based epoch index, for example
`run.log({"epoch_seconds": elapsed}, step=epoch)`. After five consecutive samples
the server multiplies their average by the remaining epoch count. Ordinary
training steps are never interpreted as epochs.

`client.queue_eta()` and `python -m mantle_sdk queue eta` report item IDs, states,
`remaining_seconds` for active training and `wait_seconds` for queued items.
Pass `estimated_seconds=900` to `client.queue_submit` or `--estimated-seconds 900`
to `queue submit` to include a queued job's estimated duration in the work ahead
of later jobs. Zero means no work ahead. It does not guarantee GPU availability.
Unknown timings are null. Paused, backfilling or parallel queues omit wait
estimates. These hints never affect job order.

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
