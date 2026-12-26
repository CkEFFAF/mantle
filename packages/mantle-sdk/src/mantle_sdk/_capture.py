"""Capture framework (m32 §4.19): turn what experiment code already produces into run data.

Three ways in, all sharing one type inference and one set of rules:

1. No code change: ``python -m mantle_sdk run -- python train.py`` (and every queue item the worker
   runs) reads stdout lines and output files according to ``.mantle/capture.toml``.
2. One line: ``mantle_sdk.autolog()`` forwards TensorBoard ``SummaryWriter.add_scalar(s)`` and
   ``wandb.log`` calls to the current run (the originals still run).
3. Explicit: ``run.capture(key, value, at={"epoch": 3})`` or ``@capture.evaluate("val")``.

Inference: numbers become scalar series; ``{label: number}`` or a 1-D sequence becomes a labelled
1-D array; nested sequences / ndarrays / tensors become N-D arrays; a list of dicts or a mixed
DataFrame becomes a table; nested dicts are flattened with ``/``. Nothing here knows what a metric
means. Standard library only; numpy, pandas, torch and tensorboard are used only when present.

Rules file (all sections optional)::

    axes = ["epoch"]                        # keys recorded as positions as well as values

    [[stdout]]
    pattern = 'Epoch (?P<epoch>\\d+) .* loss (?P<train__loss>[\\d.]+)'   # "__" in a group = "/"

    [[files]]
    glob = "outputs/eval_ep{epoch}/*.json"  # {name} in a path is read as a position
    prefix = "val/"

    [[files]]
    glob = "outputs/eval_ep{epoch}/{key}.npy"
    labels = "data/classes.txt"             # one label per line, or a JSON list
"""

from __future__ import annotations

import csv
import fnmatch
import functools
import io
import json
import math
import os
import re
import sys
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

RULES = Path(".mantle") / "capture.toml"
KEY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./@%:-]{0,159}")
MAX_FILE = 64 * 1024 * 1024


# ------------------------------------------------------------------ inference
def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    item = getattr(value, "item", None)  # numpy / torch scalars
    shape = getattr(value, "shape", None)
    if callable(item) and (shape is None or tuple(shape) == ()):
        try:
            return _number(item())
        except (TypeError, ValueError):
            return None
    return None


def _plain(value: Any) -> Any:
    """numpy / torch / pandas containers to plain lists, other values unchanged."""
    if hasattr(value, "detach") and callable(value.detach):  # torch tensor
        value = value.detach()
        if hasattr(value, "cpu"):
            value = value.cpu()
    tolist = getattr(value, "tolist", None)
    if callable(tolist) and hasattr(value, "shape"):
        return tolist()
    return value


def _is_frame(value: Any) -> bool:
    return hasattr(value, "columns") and hasattr(value, "to_dict") and hasattr(value, "index")


def _numeric_nest(value: Any, depth: int = 0) -> int | None:
    """Depth of a rectangular numeric nest (equal lengths at every level), or None."""
    if _number(value) is not None or value is None:
        return depth
    if isinstance(value, (list, tuple)) and value and depth < 4:
        depths = {_numeric_nest(v, depth + 1) for v in value}
        if len(depths) != 1 or None in depths:
            return None
        inner = [len(v) for v in value if isinstance(v, (list, tuple))]
        if inner and (len(inner) != len(value) or len(set(inner)) != 1):
            return None
        return depths.pop()
    return None


def _nums(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return [_nums(v) for v in value]
    return _number(value)


def infer(value: Any, labels: list[list[str] | None] | None = None) -> tuple[str, Any]:
    """("scalar", float) | ("array", payload) | ("table", payload) | ("dict", mapping) | ("skip", None)."""
    number = _number(value)
    if number is not None:
        return "scalar", number
    if _is_frame(value):
        columns = [str(c) for c in value.columns]
        rows = value.to_dict("split")["data"]
        if rows and all(_numeric_nest(list(r)) == 1 for r in rows):
            index = [str(i) for i in value.index]
            axes = [{"name": "row", "labels": index}, {"name": "column", "labels": columns}]
            return "array", {"axes": axes, "values": _nums(rows)}
        return "table", {"columns": columns, "rows": [[_cell(c) for c in r] for r in rows]}
    if isinstance(value, Mapping):
        items = list(value.items())
        if items and all(_number(v) is not None for _, v in items) and len(items) > 1:
            if not all(isinstance(k, str) and "/" not in k for k, _ in items):
                return "dict", value
            # A flat {label: number} map is ambiguous (several metrics or one per-label
            # vector); keep it as metrics unless labels were asked for.
            if labels is not None:
                return "array", {
                    "axes": [{"name": "label", "labels": [str(k) for k, _ in items]}],
                    "values": [_number(v) for _, v in items],
                }
        return "dict", value
    value = _plain(value)
    if isinstance(value, (list, tuple)):
        if value and all(isinstance(v, Mapping) for v in value):
            names: list[str] = []
            for row in value:
                names += [str(k) for k in row if str(k) not in names]
            names = names[:200]
            table = [[_cell(row.get(c)) for c in names] for row in value]
            return "table", {"columns": names, "rows": table}
        depth = _numeric_nest(list(value))
        if depth:
            names = ["row", "column", "z", "w"][:depth]
            axes = []
            for i, name in enumerate(names):
                axis: dict[str, Any] = {"name": name}
                if labels and i < len(labels) and labels[i] is not None:
                    axis["labels"] = labels[i]
                axes.append(axis)
            return "array", {"axes": axes, "values": _nums(list(value))}
    return "skip", None


def _cell(value: Any) -> Any:
    number = _number(value)
    if number is not None:
        return int(number) if isinstance(value, int) and not isinstance(value, bool) else number
    if value is None or isinstance(value, bool):
        return value
    return str(value)[:2000]


def _key(*parts: str) -> str | None:
    key = "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    key = re.sub(r"[^A-Za-z0-9_./@%:-]", "_", key)[:160]
    return key if KEY.fullmatch(key) else None


# ------------------------------------------------------------------ sinks
class Sink(Protocol):
    def scalars(self, values: Mapping[str, float], at: Mapping[str, float]) -> None: ...
    def result(
        self, key: str, kind: str, payload: Mapping[str, Any], at: Mapping[str, float]
    ) -> None: ...


@dataclass
class Collected:
    """A sink that only remembers (``capture check``)."""

    scalars_seen: dict[str, int] = field(default_factory=dict)
    axes_seen: set[str] = field(default_factory=set)
    results_seen: dict[str, dict[str, Any]] = field(default_factory=dict)

    def scalars(self, values: Mapping[str, float], at: Mapping[str, float]) -> None:
        for k in values:
            self.scalars_seen[k] = self.scalars_seen.get(k, 0) + 1
        self.axes_seen |= set(at)

    def result(
        self, key: str, kind: str, payload: Mapping[str, Any], at: Mapping[str, float]
    ) -> None:
        shape: Any = len(payload.get("rows", []))
        if kind == "array":
            shape, inner = [], payload["values"]
            while isinstance(inner, list):
                shape.append(len(inner))
                inner = inner[0] if inner else None
        seen = self.results_seen.setdefault(key, {"kind": kind, "count": 0, "shape": shape})
        seen["count"] += 1
        self.axes_seen |= set(at)

    def report(self) -> dict[str, Any]:
        return {
            "scalars": dict(sorted(self.scalars_seen.items())),
            "axes": sorted(self.axes_seen),
            "results": dict(sorted(self.results_seen.items())),
        }


class ClientSink:
    """Send to an existing run through the SDK transport (worker, ``run``, ``backfill``)."""

    def __init__(
        self, send: Callable[[str, str, dict[str, Any] | None], tuple[int, Any]], run_id: str
    ) -> None:
        self._send, self._run = send, run_id
        self._step = 0
        self._lock = threading.Lock()
        self.errors = 0

    def _post(self, path: str, body: dict[str, Any]) -> None:
        try:
            status, _ = self._send("POST", path, body)
        except Exception:  # noqa: BLE001 - capture never breaks the job
            status = 0
        if status not in (200, 201):
            self.errors += 1

    def scalars(self, values: Mapping[str, float], at: Mapping[str, float]) -> None:
        with self._lock:
            raw = at.get("step")
            step = int(raw) if isinstance(raw, (int, float)) and raw >= 0 else self._step
            self._step = max(self._step, step + 1)
        merged = {**{k: float(v) for k, v in at.items() if k != "step"}, **values}
        points = [
            {"key": k, "step": step, "value": v} for k, v in merged.items() if KEY.fullmatch(k)
        ]
        if points:
            self._post(f"/v1/experiments/{self._run}/metrics", {"points": points[:500]})

    def result(
        self, key: str, kind: str, payload: Mapping[str, Any], at: Mapping[str, float]
    ) -> None:
        item = {"key": key, "kind": kind, "at": dict(at), "payload": dict(payload)}
        self._post(f"/v1/research/runs/{self._run}/results", {"items": [item]})


def emit(
    sink: Sink,
    key: str,
    value: Any,
    at: Mapping[str, float] | None = None,
    labels: list[list[str] | None] | None = None,
) -> None:
    """Infer the type of ``value`` and send it under ``key``.

    Nested dicts are walked: all scalars found go out in one call (one step), arrays and tables
    one by one.
    """
    at = dict(at or {})
    flat: dict[str, float] = {}

    def walk(name: str, item: Any) -> None:
        kind, data = infer(item, labels)
        if kind == "scalar":
            if (k := _key(name)) is not None:
                flat[k] = data
        elif kind in ("array", "table"):
            if (k := _key(name)) is not None:
                sink.result(k, kind, data, at)
        elif kind == "dict":
            for sub, inner in data.items():
                walk(f"{name}/{sub}" if name else str(sub), inner)

    walk(key, value)
    if flat:
        sink.scalars(flat, at)


# ------------------------------------------------------------------ rules
@dataclass
class FileRule:
    glob: str
    prefix: str = ""
    key: str = ""
    labels: list[list[str] | None] | None = None
    regex: re.Pattern[str] | None = None
    fields: tuple[str, ...] = ()


@dataclass
class Rules:
    axes: tuple[str, ...] = ()
    stdout: list[tuple[re.Pattern[str], dict[str, str]]] = field(default_factory=list)
    files: list[FileRule] = field(default_factory=list)
    tensorboard: list[str] = field(default_factory=list)


def _template(glob: str) -> tuple[str, re.Pattern[str], tuple[str, ...]]:
    """``out/ep{epoch}/{key}.npy`` → shell glob, regex with named groups, field names."""
    names: list[str] = []
    pattern, shell = "", ""
    for part in re.split(r"(\{[A-Za-z_][A-Za-z0-9_]*\})", glob):
        if part.startswith("{") and part.endswith("}"):
            name = part[1:-1]
            names.append(name)
            pattern += f"(?P<{name}>[^/]+?)"
            shell += "*"
        else:
            shell += part
            pattern += fnmatch.translate(part)[4:-3] if part else ""
    return shell, re.compile("^" + pattern + "$"), tuple(names)


def _read_labels(root: Path, spec: Any) -> list[list[str] | None] | None:
    """Labels per axis. A path (``.txt`` one per line, or ``.json`` list) or an inline list of
    labels serves every axis; a list of paths / ``None`` gives each axis its own."""
    if spec is None:
        return None

    def load(item: Any) -> list[str] | None:
        if item is None:
            return None
        path = root / str(item)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        if path.suffix == ".json":
            try:
                data = json.loads(text)
            except ValueError:
                return None
            return [str(x) for x in data] if isinstance(data, list) else None
        return [ln.strip() for ln in text.splitlines() if ln.strip()]

    if isinstance(spec, str):
        one = load(spec)
        return [one, one, one, one] if one else None
    if isinstance(spec, list) and all(
        x is None or (isinstance(x, str) and x.endswith((".txt", ".json"))) for x in spec
    ):
        return [load(x) for x in spec]
    if isinstance(spec, list):
        labels = [str(x) for x in spec]
        return [labels, labels, labels, labels]
    return None


def load_rules(root: Path, path: Path | None = None) -> Rules:
    import tomllib

    file = path or root / RULES
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Rules()
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read capture rules: {error}") from None
    rules = Rules(axes=tuple(str(a) for a in data.get("axes", [])))
    for entry in data.get("stdout", []):
        regex = re.compile(str(entry["pattern"]))
        names = {g: g.replace("__", "/") for g in regex.groupindex}
        rules.stdout.append((regex, names))
    for entry in data.get("files", []):
        glob = str(entry["glob"])
        if glob.endswith(tuple(f"tfevents{s}" for s in ("", "*"))) or "tfevents" in glob:
            rules.tensorboard.append(glob)
            continue
        shell, regex, fields = _template(glob)
        rules.files.append(
            FileRule(
                shell,
                str(entry.get("prefix", "")),
                str(entry.get("key", "")),
                _read_labels(root, entry.get("labels")),
                regex,
                fields,
            )
        )
    return rules


# ------------------------------------------------------------------ readers
def _parse_number(text: str) -> float | int | None:
    try:
        return int(text)
    except ValueError:
        try:
            value = float(text)
        except ValueError:
            return None
        return value if math.isfinite(value) else None


def read_file(
    path: Path, labels: list[list[str] | None] | None = None
) -> Iterable[tuple[str, Any, dict[str, float]]]:
    """(sub-key, value, extra position) items from one output file, by extension."""
    suffix = path.suffix.lower()
    if path.stat().st_size > MAX_FILE:
        return
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        yield "", data, {}
    elif suffix == ".jsonl":
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            if line.strip():
                record = json.loads(line)
                if isinstance(record, dict):
                    step = record.pop("step", record.pop("global_step", i))
                    yield "", record, {"step": step} if isinstance(step, int) else {}
    elif suffix in (".csv", ".tsv"):
        text = path.read_text(encoding="utf-8")
        rows = list(csv.DictReader(io.StringIO(text), delimiter="\t" if suffix == ".tsv" else ","))
        if not rows:
            return
        columns = list(rows[0])
        axis = next((c for c in ("step", "global_step", "epoch", "iter") if c in columns), None)
        numeric = all(
            _parse_number(r[c] or "") is not None for r in rows for c in columns if c != axis
        )
        if axis and numeric:
            for r in rows:
                pos = _parse_number(r[axis] or "")
                values = {c: _parse_number(r[c] or "") for c in columns if c != axis}
                yield (
                    "",
                    values,
                    (
                        {"step" if axis in ("step", "global_step", "iter") else axis: pos}
                        if pos is not None
                        else {}
                    ),
                )
        else:
            yield (
                "",
                [
                    {
                        c: (_parse_number(v) if _parse_number(v or "") is not None else v)
                        for c, v in r.items()
                    }
                    for r in rows
                ],
                {},
            )
    elif suffix in (".npy", ".npz"):
        try:
            import numpy as np  # type: ignore[import-not-found]
        except ImportError:
            return
        loaded = np.load(path, allow_pickle=False)
        if suffix == ".npz":
            for name in loaded.files:
                yield name, loaded[name], {}
        else:
            yield "", loaded, {}
    elif suffix == ".txt":
        numbers = [_parse_number(t) for t in path.read_text(encoding="utf-8").split()]
        if numbers and all(v is not None for v in numbers):
            yield "", numbers, {}


class Capture:
    """Apply rules to stdout lines and to files under ``root``, sending to ``sink``."""

    def __init__(self, root: Path, sink: Sink, rules: Rules | None = None) -> None:
        self.root = root.resolve()
        self.sink = sink
        self.rules = rules if rules is not None else load_rules(self.root)
        self._seen: dict[Path, tuple[float, int]] = {}
        self._tb: dict[Path, int] = {}
        self.problems: list[str] = []

    @property
    def active(self) -> bool:
        return bool(self.rules.stdout or self.rules.files or self.rules.tensorboard)

    def line(self, text: str) -> None:
        for regex, names in self.rules.stdout:
            match = regex.search(text)
            if not match:
                continue
            values: dict[str, float] = {}
            at: dict[str, float] = {}
            for group, name in names.items():
                raw = match.group(group)
                number = _parse_number(raw) if raw is not None else None
                if number is None:
                    continue
                if name in self.rules.axes or name == "step":
                    at[name] = number
                values[name] = float(number)
            values.pop("step", None)
            if values or at:
                self.sink.scalars(values, at)

    def scan(self) -> int:
        """Read new or changed files once; returns how many were read."""
        read = 0
        for rule in self.rules.files:
            for path in sorted(self.root.glob(rule.glob)):
                if not path.is_file():
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                mark = (stat.st_mtime, stat.st_size)
                if self._seen.get(path) == mark:
                    continue
                rel = path.relative_to(self.root).as_posix()
                match = rule.regex.match(rel) if rule.regex else None
                fields = match.groupdict() if match else {}
                at: dict[str, float] = {}
                name_part = ""
                for name, raw in fields.items():
                    number = _parse_number(raw)
                    if name == "key":
                        name_part = raw
                    elif number is not None:
                        at[name] = number
                    else:
                        name_part = name_part or raw
                base = rule.key or name_part or (path.stem if not path.suffix == ".json" else "")
                try:
                    for sub, value, extra in read_file(path, rule.labels):
                        emit(
                            self.sink,
                            _key(rule.prefix, base, sub) or "value",
                            value,
                            {**at, **extra},
                            rule.labels,
                        )
                except (OSError, ValueError) as error:
                    self.problems.append(f"{rel}: {type(error).__name__}")
                    continue
                self._seen[path] = mark
                read += 1
        read += self._tensorboard()
        return read

    def _tensorboard(self) -> int:
        if not self.rules.tensorboard:
            return 0
        try:
            from tensorboard.backend.event_processing.event_file_loader import (  # type: ignore[import-not-found]
                EventFileLoader,
            )
        except ImportError:
            if "tensorboard" not in " ".join(self.problems):
                self.problems.append("tensorboard 未安装，跳过 tfevents 文件")
            return 0
        read = 0
        for pattern in self.rules.tensorboard:
            for path in sorted(self.root.glob(pattern)):
                done = self._tb.get(path, 0)
                count = 0
                for event in EventFileLoader(str(path)).Load():
                    count += 1
                    if count <= done or not event.HasField("summary"):
                        continue
                    values: dict[str, float] = {}
                    for v in event.summary.value:
                        if v.HasField("simple_value"):
                            values[v.tag] = float(v.simple_value)
                        elif v.HasField("tensor") and v.tensor.float_val:
                            values[v.tag] = float(v.tensor.float_val[0])
                    clean = {k: x for k, x in ((_key(t), x) for t, x in values.items()) if k}
                    if clean:
                        self.sink.scalars(clean, {"step": int(event.step)})
                self._tb[path] = count
                read += 1
        return read


class Watcher:
    """Scan files every few seconds in a thread while a job runs."""

    def __init__(self, capture: Capture, every_s: float = 10.0) -> None:
        self.capture, self.every = capture, every_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="mantle-capture", daemon=True)

    def __enter__(self) -> Watcher:
        if self.capture.rules.files or self.capture.rules.tensorboard:
            self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.capture.scan()
            except Exception:  # noqa: BLE001 - never break the job
                continue

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=self.every + 5)
        try:
            self.capture.scan()  # final results written at the end
        except Exception:  # noqa: BLE001
            pass


def find_rules(start: Path) -> Path | None:
    """The nearest ``.mantle/capture.toml`` at or above ``start`` (stops at a git root)."""
    here = start.resolve()
    for folder in (here, *here.parents):
        if (folder / RULES).is_file():
            return folder
        if (folder / ".git").exists():
            return None
    return None


# ------------------------------------------------------------------ in-process
class RunSink:
    def __init__(self, run: Any) -> None:
        self.run = run

    def scalars(self, values: Mapping[str, float], at: Mapping[str, float]) -> None:
        step = at.get("step")
        merged = {**{k: v for k, v in at.items() if k != "step"}, **values}
        self.run.log(merged, step=int(step) if isinstance(step, (int, float)) else None)

    def result(
        self, key: str, kind: str, payload: Mapping[str, Any], at: Mapping[str, float]
    ) -> None:
        self.run.log_result(key, kind, payload, at)


_patched: list[tuple[Any, str, Any]] = []


def autolog(run: Any = None) -> Callable[[], None]:
    """Forward TensorBoard and wandb logging calls to ``run`` (default: the current run).

    Returns a function that undoes the patches. The original calls still run.
    """
    from . import _run

    target = run or _run.current()
    sink = RunSink(target)

    def wrap(owner: Any, name: str, forward: Callable[..., None]) -> None:
        original = getattr(owner, name, None)
        if original is None or getattr(original, "_mantle", False):
            return

        @functools.wraps(original)
        def patched(*args: Any, **kwargs: Any) -> Any:
            result = original(*args, **kwargs)
            try:
                forward(*args, **kwargs)
            except Exception:  # noqa: BLE001 - logging must never break training
                pass
            return result

        patched._mantle = True  # type: ignore[attr-defined]
        setattr(owner, name, patched)
        _patched.append((owner, name, original))

    def scalar(
        _self: Any, tag: str, value: Any, global_step: Any = None, *a: Any, **k: Any
    ) -> None:
        at = {"step": int(global_step)} if global_step is not None else {}
        emit(sink, tag, value, at)

    def scalars(
        _self: Any, main: str, values: Mapping[str, Any], global_step: Any = None, *a: Any, **k: Any
    ) -> None:
        at = {"step": int(global_step)} if global_step is not None else {}
        emit(sink, main, dict(values), at)

    for module in ("torch.utils.tensorboard", "tensorboardX"):
        writer = getattr(sys.modules.get(module) or _try_import(module), "SummaryWriter", None)
        if writer is not None:
            wrap(writer, "add_scalar", scalar)
            wrap(writer, "add_scalars", scalars)
    wandb = sys.modules.get("wandb") or _try_import("wandb")
    if wandb is not None:

        def wlog(data: Mapping[str, Any], step: Any = None, *a: Any, **k: Any) -> None:
            emit(sink, "", dict(data), {"step": int(step)} if step is not None else {})

        wrap(wandb, "log", wlog)

    def undo() -> None:
        while _patched:
            owner, name, original = _patched.pop()
            setattr(owner, name, original)

    return undo


def _try_import(name: str) -> Any:
    try:
        return __import__(name, fromlist=["_"])
    except Exception:  # noqa: BLE001 - optional integrations only
        return None


def evaluate(
    prefix: str = "", *, axis: str | None = None, run: Any = None
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Record whatever the wrapped evaluation returns under ``prefix``.

    ``axis`` names a keyword argument (e.g. ``epoch``) whose value becomes the position.
    """

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            result = fn(*args, **kwargs)
            from . import _run

            target = run or _run.run
            if target is not None:
                at: dict[str, float] = {}
                if axis and isinstance(kwargs.get(axis), (int, float)):
                    at[axis] = kwargs[axis]
                try:
                    emit(RunSink(target), prefix, result, at)
                except Exception:  # noqa: BLE001
                    pass
            return result

        return wrapper

    return decorate


# ------------------------------------------------------------------ init
OUTPUT_DIRS = (
    "outputs",
    "output",
    "results",
    "result",
    "logs",
    "log",
    "runs",
    "eval",
    "exp",
    "experiments",
    "work_dirs",
    "checkpoints",
)


def draft_rules(root: Path) -> str:
    """A rules draft from the output files found under ``root``: numbers in paths become positions."""
    root = root.resolve()
    groups: dict[str, int] = {}
    tfevents = False
    for folder in [root / d for d in OUTPUT_DIRS if (root / d).is_dir()]:
        for path in folder.rglob("*"):
            if not path.is_file():
                continue
            if "tfevents" in path.name:
                tfevents = True
                continue
            if path.suffix.lower() not in (".json", ".jsonl", ".csv", ".tsv", ".npy", ".npz"):
                continue
            rel = path.relative_to(root).as_posix()
            template = re.sub(r"(?i)(ep|epoch|e)(\d+)", lambda m: m.group(1) + "{epoch}", rel)
            template = re.sub(r"(?i)(step|iter|it)(\d+)", lambda m: m.group(1) + "{step}", template)
            stem = Path(template).stem
            if "{" not in stem:
                template = template[: -len(Path(template).name)] + "{key}" + Path(template).suffix
            groups[template] = groups.get(template, 0) + 1
    lines = ["# Mantle 采集规则（草稿）：确认路径与位置后保存为 .mantle/capture.toml", ""]
    axes = sorted({a for t in groups for a in re.findall(r"\{(epoch|step)\}", t) if a != "step"})
    lines.append(f"axes = {json.dumps(axes)}")
    lines.append("")
    lines.append("# 训练输出里的数值（按需取消注释并修改）")
    lines.append("# [[stdout]]")
    lines.append("# pattern = 'Epoch (?P<epoch>\\\\d+).*loss[:= ]+(?P<train__loss>[\\\\d.]+)'")
    lines.append("")
    for template, count in sorted(groups.items(), key=lambda kv: -kv[1])[:20]:
        lines += ["[[files]]", f"glob = {json.dumps(template)}  # {count} 个文件", ""]
    if tfevents:
        lines += ["[[files]]", 'glob = "**/events.out.tfevents.*"', ""]
    return "\n".join(lines)


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")
