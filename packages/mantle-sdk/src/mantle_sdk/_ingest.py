"""Import metrics that a training job wrote to files (M7-03).

Training code that never calls the SDK still leaves logs behind: JSON Lines (one object per
line, as many loggers write), a JSON list of such objects, CSV with a header row, or a Hugging
Face ``trainer_state.json``.
``ingest`` reads such a file into a run, once or while the job keeps writing it.

Each record becomes one step. The step comes from ``step``, ``global_step``, ``iteration`` or
``iter`` when one holds a whole number, otherwise the run's next step is used. Nested values
are flattened (``eval/acc``); text, timestamps and private ``_`` fields are not metrics.
``"parts/METRIC": {"parts": {name: [value, samples]}, "total": 12}`` says what a mean is made of.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import _run as sdk

MAX_LINE = 1024 * 1024
MAX_STATE = 64 * MAX_LINE
KEY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,127}")
FORMATS = ("jsonl", "json", "csv", "trainer_state")
STEP_KEYS = ("step", "global_step", "iteration", "iter")
_IGNORED = frozenset({"timestamp", "time", "wall_time", "walltime", "datetime", "date"})


class Logger(Protocol):
    def log(self, values: Mapping[str, Any], step: int | None = None) -> None:
        """Accept one validated record."""


class ImportRun(sdk.Run):
    """Synchronous writer. Drain before requesting more input, even during follow."""

    def drain(self) -> None:
        if not self.flush(strict=True):
            raise sdk.MantleError("Metrics were not acknowledged")
        if time.monotonic() - self._last_sent >= self._heartbeat_every_s:
            self._heartbeat()

    def log(
        self,
        values: Mapping[str, Any],
        step: int | None = None,
        *,
        at: Mapping[str, float] | None = None,
    ) -> None:
        if step is None and self._step > 2**62:
            raise ValueError("Automatic step exceeds the server limit")
        if len(self._pending) + len(values) > min(sdk.BATCH, sdk.BUFFER_LIMIT):
            self.drain()
        if len(values) > sdk.BUFFER_LIMIT:
            raise ValueError("Record exceeds the SDK buffer")
        super().log(values, step, at=at)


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
        head = handle.read(4096).lstrip(b"\xef\xbb\xbf").lstrip()[:1]
    if not head:
        raise ValueError("Cannot detect file format, specify --format")
    if head == b"[":
        return "json"
    if head == b"{" and name.endswith(".json"):
        return "trainer_state"
    return "jsonl" if head == b"{" else "csv"


def record(
    values: Mapping[str, Any], step_keys: tuple[str, ...] = STEP_KEYS
) -> tuple[int | None, dict[str, Any]]:
    """Split one log record into its step and the values worth logging."""
    step: int | None = None
    for key in step_keys:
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
        if key not in step_keys
        and not key.startswith("_")
        and key.lower() not in _IGNORED
        and not isinstance(value, str)
    }
    return step, kept


def _number(text: str) -> float | int | None:
    if text.isdecimal():
        return int(text)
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
    stamp: tuple[int, ...] | None = None
    identity: tuple[int, int] | None = None
    tail: bytes = b""
    csv_pending: str = ""

    def lines(self) -> Iterator[str]:
        with self.path.open("rb") as handle:
            stat = os.fstat(handle.fileno())
            identity = stat.st_dev, stat.st_ino
            handle.seek(self.offset - len(self.tail))
            if self.identity != identity or handle.read(len(self.tail)) != self.tail:
                self.offset, self.partial, self.header = 0, b"", None
                self.tail, self.csv_pending = b"", ""
            self.identity = identity
            handle.seek(self.offset)
            while self.offset < stat.st_size:
                raw = handle.readline(min(MAX_LINE + 1, stat.st_size - self.offset))
                if not raw:
                    break
                self.tail = (self.tail + raw)[-128:]
                self.offset += len(raw)
                line = self.partial + raw
                if len(line) > MAX_LINE:
                    raise ValueError("Log line exceeds 1 MiB")
                if not line.endswith(b"\n"):
                    self.partial = line
                    break
                self.partial = b""
                yield line.decode("utf-8-sig").rstrip("\r\n")

    def flush_partial(self) -> Iterator[str]:
        """The last line, once the writer has stopped (it may lack a newline)."""
        if self.partial.strip():
            yield self.partial.decode("utf-8-sig").rstrip("\r")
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
            if self.header is None and not self.csv_pending:
                self.delimiter = "\t" if "\t" in line and "," not in line else ","
            self.csv_pending += line + "\n"
            if len(self.csv_pending.encode()) > MAX_LINE:
                raise ValueError("CSV record exceeds 1 MiB")
            try:
                row = next(
                    csv.reader(
                        self.csv_pending.splitlines(keepends=True),
                        delimiter=self.delimiter,
                        strict=True,
                    )
                )
            except csv.Error as error:
                if "unexpected end of data" in str(error):
                    continue
                raise ValueError("Invalid CSV record") from error
            self.csv_pending = ""
            if self.header is None:
                if len(set(row)) != len(row):
                    raise ValueError("Duplicate CSV headers")
                self.header = row
                continue
            if len(row) != len(self.header):
                counts.skipped_lines += 1
                continue
            values = {
                name: number
                for name, cell in zip(self.header, row)
                if (number := _number(cell.strip())) is not None
            }
            yield values

    def trainer_state(self, *, final: bool) -> Iterator[Mapping[str, Any]]:
        info = self.path.stat()
        stamp = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
        if stamp == self.stamp:
            return
        with self.path.open("rb") as handle:
            data = handle.read(MAX_STATE + 1)
        if len(data) > MAX_STATE:
            raise ValueError("The file exceeds 64 MiB")
        try:
            state = json.loads(data)
            if self.fmt == "json":
                history = state
            else:
                history = state.get("log_history") if isinstance(state, dict) else None
            if not isinstance(history, list) or not all(isinstance(item, dict) for item in history):
                raise ValueError(
                    "Expected a list of records"
                    if self.fmt == "json"
                    else "Expected an array of records in log_history"
                )
        except ValueError:
            if final:
                raise
            return
        self.stamp = stamp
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
    step_key: str | None = None,
) -> Imported:
    """Log every record in the file; with ``follow``, keep reading while ``keep_going()``.

    ``step_key`` names the field that counts the steps, such as ``epoch``.
    """
    step_keys = (step_key,) if step_key else STEP_KEYS
    source = Path(path)
    kind = fmt or detect(source)
    if kind not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    reader = _Reader(source, kind)
    counts = Imported(formats={kind})

    keys: set[str] = set()

    def send(found: Iterator[Mapping[str, Any]]) -> None:
        for values in found:
            step, kept = record(values, step_keys)
            if step_key and step is None:
                raise ValueError(f"A record has no whole number in {step_key}")
            if (
                any(k in values for k in step_keys)
                and step is None
                or (step is not None and step > 2**62)
            ):
                raise ValueError("Invalid training step")
            made = {k: kept.pop(k) for k in list(kept) if k.startswith("parts/")}
            for name, said in made.items():
                if not isinstance(said, dict) or not isinstance(said.get("parts"), dict):
                    raise ValueError('parts/ needs {"parts": {name: [value, samples]}}')
                if isinstance(run, sdk.Run):
                    run.log_parts(name[6:], said["parts"], step, total=said.get("total"))
            if made and not kept:
                counts.records += 1
                continue
            flat = {k.replace("@", "_"): v for k, v in sdk._flatten(kept).items()}
            if flat and step_key and step is not None:
                flat.setdefault(sdk.metric_key(step_key), step)  # Boards draw over it by name.
            if not flat:
                counts.skipped_lines += 1
                continue
            if any(
                not KEY.fullmatch(name) or not math.isfinite(value) for name, value in flat.items()
            ):
                raise ValueError("Invalid metric name or value")
            keys.update(flat)
            if len(keys) > 500:
                raise ValueError("Too many distinct metrics")
            run.log(flat, step=step)
            counts.records += 1

    while True:
        final = not follow or not keep_going()
        if kind in ("trainer_state", "json"):
            send(reader.trainer_state(final=final))
        else:
            send(reader.records(reader.lines(), counts))
            if final:
                send(reader.records(reader.flush_partial(), counts))
                if reader.csv_pending:
                    raise ValueError("Unterminated CSV record")
        if isinstance(run, ImportRun):
            run.drain()
        if final:
            break
        sleep(poll_s)
    return counts


def alive(pid: int) -> bool:
    """Whether a process is still running, without signalling it."""
    if sys.platform == "win32":
        import ctypes

        kernel = vars(ctypes)["windll"].kernel32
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
