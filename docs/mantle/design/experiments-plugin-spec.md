# Experiments plugin spec

The Experiments plugin is the reference implementation of manifest v2 and the Phase 3 gate. It turns GPU jobs into structured experiments that the agent, the panel and external apps read without a model call. Its acceptance test: metrics from a real training run on the GPU server reach the panel and the agent's context automatically.

### Scope

- In: experiment records, hypotheses, metric series, run comparison, sweep workflow, log ingestion for common formats, project panel, compiler slot.
- Out (later versions): hyperparameter optimisation, cost accounting per GPU hour, cross-project leaderboards, W&B or MLflow sync (an importer can be added as an ingestion handler).

### Record types

**Hypothesis** (scope kinds: project, task)

```json
{ "$id": "experiments/Hypothesis/1", "type": "object",
  "required": ["statement", "status"],
  "properties": {
    "statement":  {"type": "string", "maxLength": 2000},
    "motivation": {"type": "string"},
    "source_paper": {"type": "string", "format": "uuid", "description": "Paper record id, optional"},
    "status": {"enum": ["open", "testing", "supported", "refuted", "inconclusive"]},
    "conclusion": {"type": "string"} } }
```

**Experiment** (scope kinds: project, task)

```json
{ "$id": "experiments/Experiment/1", "type": "object",
  "required": ["name", "status", "primary_metric"],
  "properties": {
    "name": {"type": "string"},
    "hypothesis": {"type": "string", "format": "uuid"},
    "baseline": {"type": "string", "format": "uuid", "description": "Experiment id used as reference"},
    "config": {"type": "object", "description": "Hyperparameters and code revision"},
    "code_ref": {"type": "object", "properties": {"repo": {"type": "string"}, "commit": {"type": "string"}, "dirty": {"type": "boolean"}}},
    "dataset": {"type": "string"},
    "primary_metric": {"type": "object", "required": ["name", "goal"],
      "properties": {"name": {"type": "string"}, "goal": {"enum": ["max", "min"]}}},
    "best_metric": {"type": "object", "properties": {"name": {"type": "string"}, "value": {"type": "number"}, "step": {"type": "integer"}, "run": {"type": "string", "format": "uuid"}}},
    "final_metrics": {"type": "object", "additionalProperties": {"type": "number"}},
    "status": {"enum": ["planned", "queued", "running", "succeeded", "failed", "cancelled"]},
    "notes": {"type": "string"} } }
```

Summary template: `{{name}} [{{status}}] {{primary_metric.name}} best {{best_metric.value}} (vs baseline {{baseline_delta}})`.

**MetricSeries** (scope kinds: project, task)

```json
{ "$id": "experiments/MetricSeries/1", "type": "object",
  "required": ["experiment", "run", "name", "points_ref"],
  "properties": {
    "experiment": {"type": "string", "format": "uuid"},
    "run": {"type": "string", "format": "uuid"},
    "name": {"type": "string", "description": "e.g. val/R@50, train/loss"},
    "split": {"type": "string"},
    "points_ref": {"type": "string", "description": "Artifact id of a Parquet or CSV file with step,value,wall_time"},
    "count": {"type": "integer"}, "last": {"type": "number"}, "best": {"type": "number"} } }
```

Points live in an Artifact file, not in the record body, so a 100k-step series does not bloat the database; the record holds summary values for queries.

**Links:** `Experiment --tests--> Hypothesis`, `Experiment --ran_as--> Run` (core), `MetricSeries --of--> Experiment`, `Experiment --compares_to--> Experiment`, `Hypothesis --from--> Paper` (Papers plugin).

### Tools for agents

| Tool | Signature | Effect |
| --- | --- | --- |
| `exp_create` | `(name, hypothesis?, baseline?, config, primary_metric, dataset?)` | Creates a planned Experiment in the session scope |
| `exp_launch` | `(experiment, command, workdir, capability_attrs?)` | Submits a `compute.job` via the fabric, links the Run, sets status `queued`; needs confirmation per grant |
| `exp_compare` | `(experiments[], metrics?)` | Returns a table of final and best metrics with deltas to the baseline; reads records only |
| `exp_best` | `(scope, metric?, filter?)` | Top experiments by the primary or named metric |
| `exp_curve` | `(experiment, metric, downsample=200)` | Downsampled series for reasoning about convergence |
| `exp_conclude` | `(hypothesis, status, conclusion, evidence[])` | Updates the Hypothesis and proposes an insight memory item |
| `exp_propose_ablation` | `(experiment, factors[])` | Creates planned child Experiments, one per factor; no launch |

All read tools return compact Markdown tables with record ids so the model can cite them.

### Ingestion

Triggered on `run.completed` (and on `run_state` every 60 s while running, for live curves) for runs linked to an Experiment.

1. Locate logs: Artifacts produced by the run, plus files matching the experiment's `log_globs` (default `**/metrics.jsonl`, `**/events.out.tfevents.*`, `**/*.csv`, stdout).
2. Parse with the first matching parser: JSON Lines (`{"step":..,"<metric>":..}`), TensorBoard event files, CSV with a `step` column, or a regex parser configured per experiment for stdout.
3. Write one MetricSeries per metric, with points in a Parquet artifact; update `best_metric` and `final_metrics` on the Experiment by the goal direction.
4. Set Experiment status from the Run outcome; append `record_changed` events.
5. If a run fails, attach the last 200 lines of stderr as an Artifact and set status `failed`; no model is called.

Parsers run on the server in the worker process. Large logs are read from the device through the files capability and streamed, with a 2 GB cap per run.

### Compiler slot

Provider `experiments.recent` contributes to the plugin slot when the session scope is a project or task with experiments:

```
Experiments in project:3dssg (5 most recent, primary metric val/R@50, goal max)
| id   | name                 | status    | best  | vs baseline |
| 9a1e | edge-pool-v2         | succeeded | ...   | ...         |
| ...                                                            |
Open hypotheses: 2 (ids 41c0, 7d2b)
```

The table is built from records with no model call and capped at its slot share; it replaces the user having to paste metrics.

### Panel

- **Board:** experiments grouped by hypothesis, with status chips and best metric; filter by status, dataset, tag.
- **Compare:** select 2 to 6 experiments; metric table with deltas and overlaid curves (from MetricSeries artifacts).
- **Detail:** config diff against baseline, runs, logs, artifacts, linked notes and memory items.
- **Actions:** launch (opens a confirmation), clone with changes, conclude hypothesis, "ask the agent" with the selection pinned.
- **Compact variant** for phone: list of running and recently finished experiments with best metric.

### Permissions (manifest)

```yaml
permissions:
  - records.write: [Hypothesis, Experiment, MetricSeries]
  - records.read: [Run, Artifact, Paper]
  - capabilities.use: [compute.job, files.read]
  - events.subscribe: [run.completed, run_state]
```

Permissions are approved per user when the plugin is enabled. On a shared GPU server, `exp_launch` from a non-owner runs under the device share's restricted account.

### Acceptance tests

- [ ] A training script writing `metrics.jsonl` on the GPU server produces MetricSeries records and an updated Experiment within 60 s of completion.
- [ ] TensorBoard and CSV logs parse to the same values as the JSON Lines fixture.
- [ ] The next research session's working set contains the experiments table, and the agent answers "which run was best?" without asking the user.
- [ ] `exp_compare` output matches the panel's compare view for the same selection.
- [ ] A second user without a share cannot see the experiments or launch on the GPU server; with a `compute.job` share, their job runs under the restricted account.
- [ ] Disabling the plugin hides tools and panels; records remain and export cleanly.
