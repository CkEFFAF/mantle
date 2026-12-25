"""How busy this device is right now: processor, memory, main disk and NVIDIA GPUs."""

import csv
import os
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from .inventory import _run

type JsonObject = dict[str, JsonValue]


def _number(raw: str) -> int | None:
    """``nvidia-smi`` prints ``[N/A]`` for what a card does not report."""
    try:
        return max(0, round(float(raw)))
    except ValueError:
        return None


def gpus() -> list[JsonObject]:
    report = _run(
        "nvidia-smi",
        "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
        "--format=csv,noheader,nounits",
    )
    found: list[JsonObject] = []
    for row in csv.reader(report.splitlines(), skipinitialspace=True):
        if len(row) != 6 or (index := _number(row[0])) is None:
            continue
        found.append(
            {
                "index": index,
                "name": row[1][:120],
                "util_pct": _number(row[2]),
                "mem_used_mb": _number(row[3]),
                "mem_total_mb": _number(row[4]),
                "temp_c": _number(row[5]),
            }
        )
    return found[:64]


def gpus_of(pid: int) -> list[JsonObject]:
    """The GPUs a process and everything it started work on."""
    import psutil

    try:
        top = psutil.Process(pid)
        family = [top, *top.children(recursive=True)]
    except psutil.Error:
        return []
    cards: dict[str, JsonObject] = {}
    report = _run("nvidia-smi", "--query-gpu=index,uuid,name", "--format=csv,noheader")
    for row in csv.reader(report.splitlines(), skipinitialspace=True):
        if len(row) == 3 and (index := _number(row[0])) is not None:
            cards[row[1]] = {"index": index, "name": row[2][:120]}
    if not cards:
        return []
    pids = {process.pid for process in family}
    used = set[str]()
    report = _run("nvidia-smi", "--query-compute-apps=gpu_uuid,pid", "--format=csv,noheader")
    for row in csv.reader(report.splitlines(), skipinitialspace=True):
        if len(row) == 2 and _number(row[1]) in pids:
            used.add(row[0])
    if not used:
        used = _assigned(family, cards)
    return [card for key, card in cards.items() if key in used]


def _assigned(family: list[Any], cards: dict[str, JsonObject]) -> set[str]:
    """In a container the driver names other process numbers; what was assigned is still known."""
    import psutil

    for process in reversed(family):
        said = None
        with suppress(psutil.Error, OSError):
            said = process.environ().get("CUDA_VISIBLE_DEVICES")
        if said is None or said == os.environ.get("CUDA_VISIBLE_DEVICES"):
            continue
        names = [name.strip() for name in said.split(",")]
        return {key for key, card in cards.items() if key in names or str(card["index"]) in names}
    return set()


def read_status() -> JsonObject:
    import psutil

    # Two readings a moment apart; a single one has nothing to compare with.
    psutil.cpu_percent()
    time.sleep(0.2)
    memory = psutil.virtual_memory()
    status: JsonObject = {
        "cpu_pct": round(psutil.cpu_percent()),
        "mem_used_bytes": memory.total - memory.available,
        "mem_total_bytes": memory.total,
        "gpus": [*gpus()],
    }
    try:
        disk = psutil.disk_usage(str(Path.home()))
        status |= {"disk_used_bytes": disk.used, "disk_total_bytes": disk.total}
    except OSError:
        pass
    return status
