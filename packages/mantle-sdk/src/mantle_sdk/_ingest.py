"""Import metrics that a training job wrote to files (M7-03).

Training code that never calls the SDK still leaves logs behind: JSON Lines (one object per
line, as many loggers write), CSV with a header row, or a Hugging Face ``trainer_state.json``.
``ingest`` reads such a file into a run, once or while the job keeps writing it.

Each record becomes one step. The step comes from ``step``, ``global_step``, ``iteration`` or
``iter`` when one holds a whole number, otherwise the run's next step is used. Nested values
are flattened (``eval/acc``); text, timestamps and private ``_`` fields are not metrics.
"""

import csv
import json
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

FORMATS = ("jsonl", "csv", "trainer_state")
STEP_KEYS = ("step", "global_step", "iteration", "iter")
_IGNORED = frozenset({"timestamp", "time", "wall_time", "walltime", "datetime", "date"})


class Logger(Protocol):
    def log(self, values: Mapping[str, Any], step: int | None = None) -> None: ...


@dataclass
class Imported:
    records: int = 0
    skipped_lines: int = 0
    formats: set[str] = field(default_factory=set)


def detect(path: Path) -> str:
    """Guess the format from the file name, then from the first character."""
    name = path.name.lower()
    if name == "trainer_state.json":
        return "trainer_state"
    if name.endswith((".csv", ".tsv")):
        return "csv"
    if name.endswith((".jsonl", ".ndjson", ".log")):
        return "jsonl"
    with path.open("rb") as handle:
        head = handle.read(1).lstrip()
    if head == b"{" and name.endswith(".json"):
        return "trainer_state"
    return "jsonl" if head == b"{" else "csv"


def record(values: Mapping[str, Any]) -> tuple[int | None, dict[str, Any]]:
    """Split one log record into its step and the values worth logging."""
    step: int | None = None
    for key in STEP_KEYS:
        found = values.get(key)
        if isinstance(found, bool):
            continue
        if isinstance(found, int) or (isinstance(found, float) and found.is_integer()):
            if found >= 0:
                step = int(found)
                break
    kept = {
        key: value
        for key, value in values.items()
        if key not in STEP_KEYS
        and not key.startswith("_")
        and key.lower() not in _IGNORED
        and not isinstance(value, str)
    }
    return step, kept


def _number(text: str) -> float | int | None:
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() and "." not in text and "e" not in text else number


@dataclass
class _Reader:
    """Reads a growing file from where it last stopped, keeping an unfinished last line."""

    path: Path
    fmt: str
    offset: int = 0
    partial: bytes = b""
    header: list[str] | None = None
    delimiter: str = ","
    seen: int = 0
    """trainer_state.json: entries already read from ``log_history``."""
    stamp: tuple[int, int] | None = None

    def lines(self) -> Iterator[str]:
        with self.path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            if size < self.offset:
                # The file was replaced or truncated: start again from the top.
                self.offset, self.partial, self.header = 0, b"", None
            handle.seek(self.offset)
            data = self.partial + handle.read()
            self.offset = handle.tell()
        *complete, self.partial = data.split(b"\n")
        for raw in complete:
            yield raw.decode("utf-8", "replace").rstrip("\r")

    def flush_partial(self) -> Iterator[str]:
        """The last line, once the writer has stopped (it may lack a newline)."""
        if self.partial.strip():
            yield self.partial.decode("utf-8", "replace").rstrip("\r")
        self.partial = b""

    def records(self, lines: Iterator[str], counts: Imported) -> Iterator[Mapping[str, Any]]:
        for line in lines:
            if not line.strip():
                continue
            if self.fmt == "jsonl":
                try:
                    parsed = json.loads(line)
                except ValueError:
                    counts.skipped_lines += 1
                    continue
                if isinstance(parsed, dict):
                    yield parsed
                else:
                    counts.skipped_lines += 1
                continue
            if self.header is None:
                self.delimiter = "\t" if "\t" in line and "," not in line else ","
                self.header = next(csv.reader([line], delimiter=self.delimiter))
                continue
            row = next(csv.reader([line], delimiter=self.delimiter))
            if len(row) != len(self.header):
                counts.skipped_lines += 1
                continue
            values = {
                name: number
                for name, cell in zip(self.header, row, strict=True)
                if (number := _number(cell.strip())) is not None
            }
            yield values

    def trainer_state(self) -> Iterator[Mapping[str, Any]]:
        info = self.path.stat()
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp == self.stamp:
            return
        try:
            state = json.loads(self.path.read_text("utf-8"))
        except ValueError:
            return  # Being rewritten; read it on the next poll.
        self.stamp = stamp
        history = state.get("log_history") if isinstance(state, dict) else None
        if not isinstance(history, list):
            return
        if len(history) < self.seen:
            self.seen = 0
        for entry in history[self.seen :]:
            if isinstance(entry, dict):
                yield entry
        self.seen = len(history)


def ingest(
    run: Logger,
    path: str | os.PathLike[str],
    *,
    fmt: str | None = None,
    follow: bool = False,
    keep_going: Callable[[], bool] = lambda: True,
    poll_s: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Imported:
    """Log every record in the file; with ``follow``, keep reading while ``keep_going()``."""
    source = Path(path)
    kind = fmt or detect(source)
    if kind not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    reader = _Reader(source, kind)
    counts = Imported(formats={kind})

    def send(found: Iterator[Mapping[str, Any]]) -> None:
        for values in found:
            step, kept = record(values)
            if kept:
                run.log(kept, step=step)
                counts.records += 1

    while True:
        if kind == "trainer_state":
            send(reader.trainer_state())
        else:
            send(reader.records(reader.lines(), counts))
        if not follow or not keep_going():
            break
        sleep(poll_s)
    if kind != "trainer_state":
        send(reader.records(reader.flush_partial(), counts))
    return counts


def alive(pid: int) -> bool:
    """Whether a process is still running, without signalling it."""
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and (
                code.value == 259  # STILL_ACTIVE
            )
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    """A JSON object of hyperparameters, for ``--config``."""
    loaded = json.loads(Path(path).read_text("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("The config file must hold a JSON object")
    return loaded
