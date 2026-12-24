"""What a device card may say, from what the device reported (spec 0014)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.gateway.device_loads import read_nvidia_smi
from mantle.gateway.routes.device_overview import (
    InventorySummary,
    health,
    summarize,
)
from mantle.substrate.shares_protocol import SharedDevice

NOW = datetime(2026, 12, 22, tzinfo=UTC)
DEVICE = SharedDevice(UUID(int=1), UUID(int=2), "Desk", "online", NOW, {}, None, None, None, None)


@pytest.mark.parametrize(
    ("silent", "expected"),
    [(0, "online"), (74, "online"), (75, "unstable"), (180, "unstable"), (181, "offline")],
)
def test_health_follows_the_last_heartbeat(silent: int, expected: str) -> None:
    row = replace(DEVICE, last_seen_at=NOW - timedelta(seconds=silent))
    assert health(row, NOW, 25) == expected
    assert health(replace(row, status="offline"), NOW, 25) == "offline"
    assert health(replace(row, last_seen_at=None), NOW, 25) == "offline"


def test_summary_keeps_card_fields_and_honours_exclusions() -> None:
    data = {
        "system": {
            "family": "linux",
            "version": "6.1",
            "architecture": "x86_64",
            "host": "secret",
            "admin": "sudo",
        },
        "processor_memory": {"model": "CPU", "ram_bytes": 16 * 2**30},
        "accelerators": {"gpus": [{"model": "A100", "vram_gb": 80, "serial": "secret"}]},
        "agents_models": {"codex": True, "ollama": False, "other": True},
        "network": {"interfaces": ["192.0.2.6"]},
    }
    found = summarize(data, ())
    assert found.gpus[0].model == "A100" and found.agents == ["codex"]
    assert found.admin == "sudo"
    assert summarize({"system": {"admin": "yes"}}, ()).admin is None
    assert "secret" not in found.model_dump_json() and "192.0.2" not in found.model_dump_json()
    assert summarize(data, tuple(data)) == InventorySummary()


def test_summary_survives_a_malformed_inventory() -> None:
    data = {
        "system": "linux",
        "processor_memory": {"model": 7, "ram_bytes": True},
        "accelerators": {"gpus": [None, {"model": ""}, {"model": "T4", "vram_gb": -1}]},
        "agents_models": {"claude": "yes"},
    }
    found = summarize(data, ())
    assert [(gpu.model, gpu.vram_gb) for gpu in found.gpus] == [("T4", None)]
    assert found.family is None and found.ram_bytes is None and found.agents == []


def test_nvidia_smi_output_is_read_line_by_line() -> None:
    found = read_nvidia_smi(
        "0, NVIDIA GeForce RTX 3090, 97, 20480, 24576, 71\n"
        "1, NVIDIA A2, [N/A], [N/A], 15356, 40\n"
        "999, Broken, 5, 1, 2, 3\n"
        "2, Odd, 300, 1, 2, 3\n"
        "NVIDIA-SMI has failed\n"
    )
    assert [(g.index, g.util_pct, g.mem_used_mb) for g in found] == [
        (0, 97, 20480),
        (1, None, None),
    ]
    assert read_nvidia_smi("") == []
