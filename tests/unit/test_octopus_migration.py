"""Offline Octopus migration inputs cannot confer authority."""

import hashlib
import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mantle.importer.analysis import analyze
from mantle.importer.octopus import _private, export_octopus
from mantle.importer.octopus_memory import Snapshot, _memory
from mantle.importer.recipes import Archive
from mantle.ops.admin import run_admin
from mantle.substrate.imports_protocol import ImportErrorCode

AT = datetime(2026, 1, 2, tzinfo=UTC)


def test_review_fingerprints_are_separate_from_import_text(tmp_path: Path) -> None:
    snapshot = Snapshot()
    base: dict[str, object] = {
        "id": "row",
        "namespace": "agent_x",
        "assertion": "  中文偏好  ",
        "occurred_at": AT,
        "created_at": AT,
        "action": "create",
        "candidate_type": "Preference",
    }
    first = _memory(base, snapshot)
    assert first and first["text"] == "中文偏好" and first["fact_kind"] == "preference"
    assert "action" not in first and "tier" not in first
    assert snapshot.manual == [
        {
            "original_id": first["id"],
            "action": "create",
            "content_sha256": hashlib.sha256("中文偏好".encode()).hexdigest(),
        }
    ]
    hidden = json.dumps(snapshot.report("c" * 64, "shared"), ensure_ascii=False)
    assert "中文偏好" not in hidden and "agent_x" not in hidden
    for i, (source, expected) in enumerate(
        (("Task", "todo"), ("Decision", "decision"), ("Unknown", "fact"))
    ):
        auto = _memory(
            {**base, "namespace": f"agent_{i}", "action": None, "candidate_type": source}, snapshot
        )
        assert auto and auto["id"] != first["id"] and auto["fact_kind"] == expected
    assert len(snapshot.manual) == 1
    for value in (None, " ", "x" * 4001, "password=example-hidden", "token=[redacted]"):
        assert _memory({**base, "assertion": value}, snapshot) is None
    assert snapshot.invalid == 3 and snapshot.redacted == 2 and snapshot.memories == 4
    with pytest.raises(ImportErrorCode):
        _memory({**base, "occurred_at": AT.replace(tzinfo=None)}, snapshot)
    target = tmp_path / "review.json"
    with _private(target) as writer:
        writer.write(hidden.encode())
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError), _private(target):
        pytest.fail("overwrote existing review")


async def test_upload_cannot_mark_its_own_memories_confirmed(tmp_path: Path) -> None:
    source = tmp_path / "fake.jsonl"
    row = {
        "type": "memory",
        "id": "atom-" + "0" * 64,
        "text": "I prefer meters.",
        "fact_kind": "preference",
        "tier": "confirmed",
        "trust": "trusted",
        "handwritten": True,
        "actor": "user",
    }
    source.write_text(
        '{"format":"mantle-import/v1","recipe":"octopus"}\n' + json.dumps(row) + "\n",
        encoding="utf8",
    )
    archive = Archive(source, AT)
    (entity,) = list(archive.parse())
    assert archive.skipped["unknown_fields"] == 4
    prepared = await analyze(entity, AT, None)
    assert len(prepared.facts) == 1 and prepared.facts[0].text == row["text"]
    assert not ({"handwritten", "tier", "actor", "trust"} & entity.model_dump().keys())


def test_operator_flags_refuse_ambiguous_or_implicit_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def unused(url: str) -> bool:
        pytest.fail("Unexpected connection")

    def never(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Unexpected export")

    target, report = tmp_path / "bundle.jsonl", tmp_path / "report.json"
    monkeypatch.setenv("MANTLE_OCTOPUS_DSN", "source-fixture")
    monkeypatch.delenv("MANTLE_OCTOPUS_MEMORY_DSN", raising=False)
    args = ["import", "octopus", "--user-id", "7", "--output", str(target)]
    for options in (
        ["--memory-agent", "x"],
        ["--memory-source", "shared"],
        ["--memory-source", "separate", "--report", str(report), "--memory-agent", "x"],
    ):
        assert run_admin(unused, args + options, octopus_export=never) == 2
    with pytest.raises(ImportErrorCode):
        export_octopus("source-fixture", 7, target, memory_source="separate", report=report)
    with pytest.raises(ImportErrorCode):
        export_octopus("source-fixture", 7, target, memory_dsn="extra")
    monkeypatch.setenv("MANTLE_OCTOPUS_MEMORY_DSN", "extra-fixture")
    separate = [*args, "--memory-source", "separate", "--report", str(report)]
    assert run_admin(unused, separate, octopus_export=never) == 2

    def check(*args: Any, **kwargs: Any) -> None:
        assert kwargs["memory_dsn"] == "extra-fixture" and kwargs["agents"] == ("x",)
        raise ValueError("extra-fixture source-fixture")

    assert run_admin(unused, [*separate, "--memory-agent", "x"], octopus_export=check) == 1
    output = capsys.readouterr()
    assert (
        "extra-fixture" not in output.out + output.err
        and "source-fixture" not in output.out + output.err
    )
    assert not target.exists() and not report.exists()
