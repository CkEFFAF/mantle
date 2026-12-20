"""Exercise all R-09 transports through the module dispatcher without network calls."""

import json
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import mantle_sdk._research as research
import pytest

SCOPE = f"user:{UUID(int=1)}/domain:research/project:lab"
BOARDS = "/v1/research/boards"
SNAPSHOTS = "/v1/research/snapshots"
EXPORT = "/v1/research/exports/table"
QUERY = "?" + urlencode({"scope": SCOPE})
ID = str(UUID(int=2))
BASE = str(UUID(int=3))
OBJ = {"id": ID}
DEFINITION = {"widgets": [{"type": "tile", "metric": "loss", "run": {"variant": "lab/v2"}}]}
SPEC = {
    "rows": [{"kind": "baseline", "id": BASE, "label": "测试"}],
    "metrics": [{"key": "loss", "label": "Loss", "goal": "min"}],
}
TABLE = {"text": "method,Loss\n测试,0.12\n", "warnings": ["different_steps"]}


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> Mock:
    transport = Mock()
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope, transport=transport))
    return transport


@pytest.mark.parametrize(
    ("argv", "method", "path", "body", "reply"),
    [
        (["board", "list"], "GET", BOARDS + QUERY, None, [OBJ]),
        (["board", "show", ID], "GET", f"{BOARDS}/{ID}", None, OBJ),
        (["--scope", SCOPE, "board", "refresh", ID], "POST", f"{BOARDS}/{ID}/refresh", {}, OBJ),
        (["snapshot", "list"], "GET", SNAPSHOTS + QUERY, None, [OBJ]),
        (["snapshot", "show", ID], "GET", f"{SNAPSHOTS}/{ID}", None, OBJ),
        (
            [f"--scope={SCOPE}", "snapshot", "status", ID],
            "GET",
            f"{SNAPSHOTS}/{ID}/status",
            None,
            OBJ,
        ),
        (["snapshot", "version", ID], "POST", f"{SNAPSHOTS}/{ID}/versions", {}, OBJ),
    ],
)
def test_resource_commands(
    send: Mock,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    method: str,
    path: str,
    body: object,
    reply: object,
) -> None:
    send.return_value = (200, reply)
    assert entry.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == reply
    send.assert_called_once_with(method, path, body)


def test_board_replacement_explicit_version_and_conflict(
    send: Mock, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "board.json"
    path.write_text(json.dumps(DEFINITION), encoding="utf8")
    flags = ["--definition", str(path), "--name", "Compare"]
    send.side_effect = [(201, OBJ), (200, OBJ), (409, {"error": "private"})]
    assert entry.main(["board", "create", *flags, "--baseline", BASE]) == 0
    assert send.call_args.args == (
        "POST",
        BOARDS,
        {"scope": SCOPE, "baseline_id": BASE, "name": "Compare", "definition": DEFINITION},
    )
    edit = ["board", "update", ID, *flags, "--version", "4"]
    assert entry.main(edit) == 0
    assert send.call_args.args == (
        "PUT",
        f"{BOARDS}/{ID}",
        {"version": 4, "baseline_id": None, "name": "Compare", "definition": DEFINITION},
    )
    capsys.readouterr()
    assert entry.main(edit) == 1
    captured = capsys.readouterr()
    assert not captured.out and "409" in captured.err and "private" not in captured.err
    assert send.call_count == 3


def test_freeze_and_export(send: Mock, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(SPEC, ensure_ascii=False), encoding="utf-8-sig")
    spec = ["--spec", str(path)]
    send.side_effect = [(201, OBJ), (201, OBJ), (200, TABLE), (200, TABLE)]
    for kind in ("table", "figure"):
        assert (
            entry.main(
                ["snapshot", "create", *spec, *(["--kind", "figure"] if kind == "figure" else [])]
            )
            == 0
        )
        assert send.call_args.args == (
            "POST",
            SNAPSHOTS,
            {"scope": SCOPE, "kind": kind, "spec": SPEC},
        )
    capsys.readouterr()
    assert entry.main(["export", "table", *spec, "--format", "csv"]) == 0
    assert send.call_args.args == (
        "POST",
        EXPORT,
        {"scope": SCOPE, "format": "csv", "spec": SPEC, "options": {}},
    )
    assert json.loads(capsys.readouterr().out) == TABLE
    assert (
        entry.main(
            [
                "export",
                "table",
                *spec,
                "--text",
                "--format",
                "csv",
                "--decimals",
                "0",
                "--no-bold-best",
                "--underline-second",
                "--no-sources",
            ]
        )
        == 0
    )
    assert send.call_args.args[2]["options"] == {
        "decimals": 0,
        "bold_best": False,
        "underline_second": True,
        "sources": False,
    }
    captured = capsys.readouterr()
    assert captured.out == TABLE["text"] and captured.err.strip() == "mantle: different_steps"
    assert send.call_count == 4


def test_snapshot_preview_remains_offline_and_cannot_also_create(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    preview = Mock(return_value={"config": {"batch": 16}})
    connect = Mock(side_effect=AssertionError("unexpected client"))
    monkeypatch.setattr(cli, "connect", connect)
    monkeypatch.setattr(research, "snapshot", preview)
    cfg = tmp_path / "train.json"
    cfg.write_text('{"batch":16}', encoding="utf-8")
    assert (
        entry.main(
            [
                "snapshot",
                "--print",
                "--config",
                str(cfg),
                "--split-name",
                "train",
                "--split-path",
                "fold.txt",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == preview.return_value
    preview.assert_called_once_with({"batch": 16}, split={"name": "train", "paths": ["fold.txt"]})
    for args in ([], ["--print", "create", "--spec", str(cfg)], ["--config", str(cfg), "list"]):
        with pytest.raises(SystemExit) as caught:
            entry.main(["snapshot", *args])
        assert caught.value.code == 2
    cfg.write_text("private", encoding="utf-8")
    assert entry.main(["snapshot", "--print", "--config", str(cfg)]) == 1
    assert "private" not in capsys.readouterr().err
    connect.assert_not_called()


def test_invalid_sources_and_replies_do_not_leak(
    send: Mock, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MANTLE_SCOPE")
    client = sdk.connect(transport=send)
    for invalid in ("item/other", "", ID + "?scope=unexpected"):
        with pytest.raises(sdk.MantleError, match="UUID"):
            client.board_refresh(invalid)
        with pytest.raises(sdk.MantleError, match="UUID"):
            client.snapshot_status(invalid)
    with pytest.raises(sdk.MantleError, match="scope"):
        client.snapshots()
    with pytest.raises(sdk.MantleError, match="version"):
        client.board_update(ID, 0, "x", DEFINITION)
    with pytest.raises(sdk.MantleError, match="figure"):
        client.snapshot_create(SPEC, kind="file")
    with pytest.raises(sdk.MantleError, match="csv"):
        client.export_table(SPEC, format="html")
    path = tmp_path / "private.json"
    for content in ("oops private", "[1]"):
        path.write_text(content, encoding="utf8")
        assert entry.main(["export", "table", "--spec", str(path)]) == 1
        captured = capsys.readouterr()
        assert not captured.out and "private" not in captured.err
    send.assert_not_called()
    for malformed in ({"text": "private"}, {**TABLE, "warnings": [1]}, {**TABLE, "text": None}):
        send.return_value = (200, malformed)
        with pytest.raises(sdk.MantleError, match="Invalid comparison"):
            client.export_table(SPEC, scope=SCOPE)
