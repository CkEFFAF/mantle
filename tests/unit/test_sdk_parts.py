"""What a metric is the mean of (0024 §3.2)."""

import json
from pathlib import Path
from typing import Any

import mantle_sdk as mantle
import pytest
from mantle_sdk import _ingest as ingest
from mantle_sdk import _run as sdk


class Kept(sdk.Run):
    def __init__(self) -> None:
        self.kept: list[tuple[str, str, Any, Any]] = []
        self.logged: list[tuple[int | None, dict[str, Any]]] = []
        self._step = 8

    def log_result(self, key: str, kind: str, payload: Any, at: Any = None) -> None:
        self.kept.append((key, kind, payload, at))

    def log(self, values: Any, step: int | None = None, **_: Any) -> None:
        self.logged.append((step, dict(values)))


def test_a_mean_says_what_it_is_made_of(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Kept()
    monkeypatch.setattr(sdk, "run", run)
    mantle.parts("val/mAcc@1", {"chair": (81.5, 340), "lamp": (0, 1)}, step=4)
    mantle.parts("val/mAcc@1", {"lamp": (100.0, 1)}, total=12)
    key, kind, payload, at = run.kept[0]
    assert (key, kind, at) == ("parts/val/mAcc_1", "table", {"step": 4})
    assert payload["rows"] == [["chair", 81.5, 340], ["lamp", 0.0, 1]]
    assert payload["meta"] == {"total": 2}
    assert run.kept[1][2]["meta"] == {"total": 12} and run.kept[1][3] == {"step": 7}
    for parts, total in (({}, None), ({"a": (float("nan"), 1)}, None), ({"a": (1, -1)}, None),
                         ({"a": (1, 1), "b": (1, 1)}, 1)):  # fmt: skip
        with pytest.raises(ValueError, match="Give"):
            mantle.parts("x", parts, total=total)


def test_nothing_is_kept_where_nothing_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sdk, "run", sdk._Disabled())
    mantle.parts("x", {"a": (1, 1)})


def test_a_log_file_can_say_it_too(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    said = {"parts": {"lamp": [100, 1]}, "total": 12}
    rows = [{"epoch": 2, "parts/val/mAcc@1": said}, {"epoch": 4, "loss": 1, "parts/val/x": said}]
    file.write_text("".join(json.dumps(r) + "\n" for r in rows))
    run = Kept()
    counts = ingest.ingest(run, file, step_key="epoch")
    assert counts.records == 2
    assert run.logged == [(4, {"loss": 1.0, "epoch": 4})]
    assert [(k, a) for k, _, _, a in run.kept] == [
        ("parts/val/mAcc_1", {"step": 2}),
        ("parts/val/x", {"step": 4}),
    ]
    file.write_text(json.dumps({"epoch": 2, "parts/x": [1]}) + "\n")
    with pytest.raises(ValueError, match="parts/"):
        ingest.ingest(run, file, step_key="epoch")
