"""How busy this device is right now: processor, memory, main disk and NVIDIA GPUs."""

import csv
import time
from pathlib import Path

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
