"""SDK capture framework (m32 §4.19): generic inference, rules, sources, CLI. No network."""

import json
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import mantle_sdk._capture as cp
import mantle_sdk._cli as cli
from mantle_sdk._research import Events
from mantle_sdk._supervise import capture_for, capture_watch, supervise


class Recorder:
    def __init__(self) -> None:
        self.scalar_calls: list[tuple[dict, dict]] = []
        self.results: list[tuple[str, str, dict, dict]] = []

    def scalars(self, values, at):  # noqa: ANN001
        self.scalar_calls.append((dict(values), dict(at)))

    def result(self, key, kind, payload, at):  # noqa: ANN001
        self.results.append((key, kind, dict(payload), dict(at)))


def test_inference_is_generic() -> None:
    assert cp.infer(3) == ("scalar", 3.0)
    assert cp.infer(float("nan"))[0] == "skip"
    kind, arr = cp.infer([[1, 2], [3, 4]], [["a", "b"], None])
    assert kind == "array" and arr["values"] == [[1.0, 2.0], [3.0, 4.0]]
    assert arr["axes"] == [{"name": "row", "labels": ["a", "b"]}, {"name": "column"}]
    assert cp.infer([1, 2, 3])[1]["axes"] == [{"name": "row"}]
    kind, table = cp.infer([{"cls": "a", "r": 0.5}, {"cls": "b", "r": 0.7, "n": 3}])
    assert kind == "table" and table["columns"] == ["cls", "r", "n"]
    assert table["rows"] == [["a", 0.5, None], ["b", 0.7, 3]]
    assert cp.infer({"acc": 1, "loss": 2})[0] == "dict"  # several metrics
    assert cp.infer({"a": 1, "b": 2}, [None])[0] == "array"  # labels asked for: a vector
    assert cp.infer([[1, 2], [3]])[0] == "skip"  # ragged


def test_emit_walks_dicts_and_mixed_values() -> None:
    sink = Recorder()
    cp.emit(
        sink, "val", {"acc": 0.9, "pr": {"R@1": 0.5}, "confusion": [[1, 0], [0, 1]]}, {"epoch": 2}
    )
    assert sink.scalar_calls == [({"val/acc": 0.9, "val/pr/R@1": 0.5}, {"epoch": 2})]
    assert sink.results[0][:2] == ("val/confusion", "array")


def test_ndarray_tensor_and_dataframe_duck_types() -> None:
    class Arr:
        shape = (2, 2)

        def tolist(self):
            return [[1, 2], [3, 4]]

    class Scalar:
        shape = ()

        def item(self):
            return 0.25

    assert cp.infer(Scalar()) == ("scalar", 0.25)
    assert cp.infer(Arr())[0] == "array"

    class Frame:
        columns = ["x", "y"]
        index = ["r1", "r2"]

        def to_dict(self, orient):
            return {"data": [[1, 2], [3, 4]]}

    kind, payload = cp.infer(Frame())
    assert kind == "array" and payload["axes"][0]["labels"] == ["r1", "r2"]


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".mantle").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "data" / "classes.txt").write_text("cat\ndog\n")
    for ep in (1, 2):
        out = root / "outputs" / f"eval_ep{ep}"
        out.mkdir(parents=True)
        (out / "metrics.json").write_text(
            json.dumps({"acc": 0.5 + ep / 10, "per_class": [{"c": "cat", "r": 0.4}]})
        )
        (out / "confusion.json").write_text(json.dumps([[5, 1], [2, 7]]))
    (root / ".mantle" / "capture.toml").write_text(
        """
axes = ["epoch"]

[[stdout]]
pattern = 'Epoch (?P<epoch>\\d+) loss (?P<train__loss>[\\d.]+)'

[[files]]
glob = "outputs/eval_ep{epoch}/metrics.json"
prefix = "val"

[[files]]
glob = "outputs/eval_ep{epoch}/confusion.json"
key = "val/confusion"
labels = "data/classes.txt"
"""
    )
    return root


def test_rules_apply_to_stdout_and_files(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    sink = Recorder()
    capture = cp.Capture(root, sink)
    capture.line("Epoch 3 loss 0.25\n")
    capture.line("nothing here\n")
    assert sink.scalar_calls == [({"epoch": 3.0, "train/loss": 0.25}, {"epoch": 3})]
    assert capture.scan() == 4
    assert ({"val/acc": 0.6}, {"epoch": 1}) in sink.scalar_calls
    confusion = [r for r in sink.results if r[0] == "val/confusion"]
    assert [r[3] for r in confusion] == [{"epoch": 1}, {"epoch": 2}]
    assert confusion[0][2]["axes"][0] == {"name": "row", "labels": ["cat", "dog"]}
    tables = [r for r in sink.results if r[1] == "table"]
    assert tables[0][0] == "val/per_class"
    assert capture.scan() == 0  # unchanged files are not read twice


def test_check_init_and_backfill_cli(tmp_path: Path, capsys, monkeypatch) -> None:  # noqa: ANN001
    root = _repo(tmp_path)
    log = tmp_path / "train.log"
    log.write_text("Epoch 1 loss 0.9\nEpoch 2 loss 0.5\n")
    assert cli.main(["capture", "check", "--dir", str(root), "--log", str(log)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["files"] == 4 and report["axes"] == ["epoch"]
    assert report["scalars"]["train/loss"] == 2
    assert report["results"]["val/confusion"] == {"kind": "array", "count": 2, "shape": [2, 2]}
    assert cli.main(["capture", "init", "--dir", str(root)]) == 0
    draft = json.loads(capsys.readouterr().out)["draft"]
    assert 'glob = "outputs/eval_ep{epoch}/{key}.json"' in draft and 'axes = ["epoch"]' in draft
    sent = []
    send = Mock(side_effect=lambda m, p, b: (sent.append((p, b)), (201, {}))[1])
    monkeypatch.setattr(cli, "connect", lambda scope: types.SimpleNamespace(_send=send))
    run = "0190a000-0000-7000-8000-000000000009"
    assert cli.main(["capture", "backfill", "--run", run, "--dir", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["send_errors"] == 0
    paths = {p for p, _ in sent}
    assert paths == {f"/v1/experiments/{run}/metrics", f"/v1/research/runs/{run}/results"}


def test_supervised_job_is_captured_without_code_changes(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    sent = []
    send = Mock(side_effect=lambda m, p, b: (sent.append((p, b)), (201, {}))[1])
    capture = capture_for(root, send, "run-1")
    assert capture is not None
    events = Mock(spec=Events)
    with capture_watch(capture):
        code = supervise(
            [sys.executable, "-c", "print('Epoch 7 loss 0.125', flush=True)"],
            events,
            cwd=str(root),
            on_line=capture.line,
        )
    assert code == 0
    metrics = [b for p, b in sent if p.endswith("/metrics")]
    assert {"key": "train/loss", "step": 0, "value": 0.125} in metrics[0]["points"]
    assert any(p.endswith("/results") for p, _ in sent)  # final scan after the job
    assert capture_for(tmp_path, send, "run-1") is None  # no rules: nothing to do


def test_autolog_and_evaluate_forward_to_the_run(monkeypatch) -> None:  # noqa: ANN001
    calls = []

    class Writer:
        def add_scalar(self, tag, value, global_step=None):  # noqa: ANN001
            calls.append(("orig", tag))

    tb = types.ModuleType("torch.utils.tensorboard")
    tb.SummaryWriter = Writer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch.utils.tensorboard", tb)
    monkeypatch.delitem(sys.modules, "wandb", raising=False)
    monkeypatch.setattr(cp, "_try_import", lambda name: None)
    run = Mock()
    undo = cp.autolog(run)
    Writer().add_scalar("train/loss", 0.5, global_step=10)
    assert calls == [("orig", "train/loss")]
    run.log.assert_called_once_with({"train/loss": 0.5}, step=10)
    undo()
    assert not getattr(Writer.add_scalar, "_mantle", False)

    @cp.evaluate("val", axis="epoch", run=run)
    def evaluate(model, *, epoch):  # noqa: ANN001
        return {"acc": 0.8, "per_class": {"a": 0.5}}

    assert evaluate(None, epoch=4) == {"acc": 0.8, "per_class": {"a": 0.5}}
    run.log.assert_called_with({"epoch": 4, "val/acc": 0.8, "val/per_class/a": 0.5}, step=None)
