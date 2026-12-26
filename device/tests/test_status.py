"""The device reports how busy it is, and leaves out what it cannot read."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from mantle_device import status
from mantle_device.features import FEATURES, SYSTEM_STATUS
from mantle_device.operations import Operations


async def test_status_reads_this_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = (
        "0, NVIDIA RTX 3090, 97, 21504, 24576, 71\n1, NVIDIA RTX 3090, [N/A], 5, 24576, 40\nbad\n"
    )
    monkeypatch.setattr(status, "_run", lambda *_: report)
    found = await Operations(tmp_path).run("system.status", {}, lambda *_: None)  # type: ignore[arg-type]
    assert isinstance(found, dict)
    assert 0 <= found["cpu_pct"] <= 100 and 0 < found["mem_used_bytes"] < found["mem_total_bytes"]
    assert found["disk_used_bytes"] <= found["disk_total_bytes"]
    first, second = found["gpus"]
    assert (first["index"], first["util_pct"], first["mem_used_mb"]) == (0, 97, 21504)
    assert second["util_pct"] is None and second["temp_c"] == 40
    assert SYSTEM_STATUS in FEATURES


def test_a_machine_without_nvidia_has_no_gpus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status, "_run", lambda *_: "")
    assert status.gpus() == []


CARDS = "0, GPU-aa, NVIDIA RTX 3090\n1, GPU-bb, NVIDIA RTX 3090\n"


def test_the_gpus_of_a_command_are_those_its_processes_are_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "print(1, flush=True); import time; time.sleep(30)"],
        stdout=subprocess.PIPE,
        env={**os.environ, "CUDA_VISIBLE_DEVICES": "0"},
    )
    try:
        assert child.stdout is not None
        child.stdout.readline()
        apps = f"GPU-bb, {child.pid}\nGPU-aa, 1\n"
        monkeypatch.setattr(
            status, "_run", lambda _, query, *__: apps if "compute-apps" in query else CARDS
        )
        card = {"index": 1, "name": "NVIDIA RTX 3090"}
        assert status.gpus_of(os.getpid()) == [card]
        # The driver does not know its number (a container): what it was given counts.
        apps = "GPU-bb, 1\n"
        assert status.gpus_of(os.getpid()) == [{**card, "index": 0}]
        assert status.gpus_of(2**22 + 5) == []
        monkeypatch.setattr(status, "_run", lambda *_: "")
        assert status.gpus_of(os.getpid()) == []
    finally:
        child.kill()
        child.wait()
