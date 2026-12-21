"""Codebase scan and open-source export (m32 §4.17): read with ast, never executed."""

import json
from pathlib import Path

import pytest
from mantle_sdk import _codebase as cb
from mantle_sdk._cli import main

DATASET = '''
import torch
from torch.utils.data import Dataset


class TailDataset(Dataset):
    """Long-tail split with re-sampling."""

    def __init__(self, root, split="train"):
        self.root = root

    def __getitem__(self, i):
        return i

    def __len__(self):
        return 10
'''
MODEL = '''
import torch.nn as nn
from .blocks import Block


class EdgeNet(nn.Module):
    """Edge-pooled backbone."""

    def __init__(self, dim):
        super().__init__()
        self.encoder = Block(dim)
        self.head = nn.Linear(dim, 10)

    def forward(self, x, mask=None):
        return self.head(self.encoder(x))


class FocalLoss(nn.Module):
    def forward(self, logits, target):
        return logits
'''
TRAIN = '''
"""Train EdgeNet."""
import argparse
from models.net import EdgeNet
from data.tail import TailDataset
CACHE = "/home/alice/cache"

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--config")
    p.add_argument("--lr", type=float)
    raise SystemExit("never run by the scanner")
'''


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for rel, text in {
        "data/__init__.py": "",
        "data/tail.py": DATASET,
        "models/__init__.py": "",
        "models/net.py": MODEL,
        "models/blocks.py": "class Block:\n    def __init__(self, d):\n        pass\n",
        "scratch/notes.py": "x = 1\n",
        "train.py": TRAIN,
        "configs/base.yaml": "lr: 0.1\nwandb_api_key: abc\nepochs: 90\n",
        "requirements.txt": "torch>=2.1\n# comment\nnumpy\n",
    }.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_scan_finds_data_model_loss_entry_and_configs(repo: Path) -> None:
    card, excerpts = cb.scan(repo)
    assert [d["name"] for d in card["datasets"]] == ["TailDataset"]
    assert card["datasets"][0]["init_args"] == ["root", "split"]
    assert "__getitem__" in card["datasets"][0]["methods"]
    (model,) = card["models"]
    assert model["name"] == "EdgeNet"
    assert model["doc"] == "Edge-pooled backbone."
    assert model["submodules"] == [["encoder", "Block(dim)"], ["head", "nn.Linear(dim, 10)"]]
    assert model["forward_args"] == ["x", "mask"]
    assert [x["name"] for x in card["losses"]] == ["FocalLoss"]
    (entry,) = card["entry"]
    assert entry["path"] == "train.py"
    assert entry["kind"] == "train"
    assert entry["flags"] == ["--config", "--lr"]
    assert card["frameworks"] == ["PyTorch"]
    assert card["configs"] == [
        {"path": "configs/base.yaml", "keys": ["lr", "wandb_api_key", "epochs"]}
    ]
    assert any(w["key"] == "wandb_api_key" for w in card["warnings"])
    assert card["deps"] == ["torch>=2.1", "numpy"]
    assert "class EdgeNet" in excerpts["models/net.py:EdgeNet"]["code"]
    assert set(card) - {"commit", "branch"} <= set(cb.scan(repo, excerpts=False)[0])
    assert cb.scan(repo, excerpts=False)[1] == {}


def test_export_follows_imports_redacts_and_reports(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "release"
    result = cb.export(repo, out, license_name="MIT", holder="Lab", results="| a | b |")
    files = set(result["files"])
    assert {"train.py", "models/net.py", "models/blocks.py", "data/tail.py"} <= files
    assert "scratch/notes.py" not in files
    config = (out / "configs/base.yaml").read_text(encoding="utf-8")
    assert "wandb_api_key: <REDACTED>" in config
    assert "epochs: 90" in config
    assert "Copyright (c)" in (out / "LICENSE").read_text(encoding="utf-8")
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert "`EdgeNet`" in readme and "`encoder` = `Block(dim)`" in readme
    assert "python train.py --config configs/base.yaml" in readme
    assert "| a | b |" in readme
    assert {"path": "train.py", "kind": "本机绝对路径", "line": 6} in result["findings"]
    assert "train.py` 第 6 行" in (out / "EXPORT_REPORT.md").read_text(encoding="utf-8")
    assert (out / "train.py").read_text(encoding="utf-8") == (repo / "train.py").read_text(
        encoding="utf-8"
    )
    with pytest.raises(ValueError, match="outside"):
        cb.export(repo, repo / "release")


def test_results_table_marks_best() -> None:
    record = {
        "table": {
            "spec": {
                "rows": [{"id": "a", "label": "base"}, {"id": "b", "label": "edge"}],
                "metrics": [{"key": "acc", "label": "Acc", "goal": "max"}],
            },
            "cells": [
                {"row": 0, "metric": "acc", "value": 0.71},
                {"row": 1, "metric": "acc", "value": 0.74},
            ],
            "best": {"acc": "b"},
        }
    }
    text = cb.results_table(record)
    assert "| 方法 | Acc ↑ |" in text
    assert "| edge | **0.74** |" in text
    assert cb.results_table({}) == ""


def test_cli_scan_prints_card_offline(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MANTLE_TOKEN", raising=False)
    assert main(["codebase", "scan", "--path", str(repo)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["card"]["models"][0]["name"] == "EdgeNet"
    assert "models/net.py:EdgeNet" in printed["excerpts"]
    assert main(["codebase", "scan", "--path", str(repo), "--push"]) == 1
    assert "--repo" in capsys.readouterr().err
