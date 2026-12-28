"""Offline CLI and transport contract for weekly reports and draft diagnostics."""

import json
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

SCOPE = f"user:{UUID(int=8)}/project:lab"
DOC = str(UUID(int=9))
REPORTS = "/v1/research/reports"
CHECK = "/v1/research/drafts/check"
WEEK = {"body": "# 研究周报\n", "template_version": 2}
ISSUES = {
    "materials": [],
    "warnings": [{"kind": "text", "code": "2", "reason": "unsourced_number"}],
}


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> Mock:
    transport = Mock()
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=transport))
    return transport


def test_report_commands(send: Mock, capsys: pytest.CaptureFixture[str]) -> None:
    send.side_effect = [(200, [WEEK]), (201, WEEK), (200, WEEK)]
    assert entry.main(["report", "list", "--period", "this"]) == 0
    assert json.loads(capsys.readouterr().out) == [WEEK]
    assert send.call_args.args == (
        "GET",
        REPORTS + "?" + urlencode({"scope": SCOPE, "period": "this"}),
        None,
    )
    assert entry.main(["report", "generate", "--text"]) == 0
    assert send.call_args.args == (
        "POST",
        REPORTS + "/generate",
        {"scope": SCOPE, "period": "last"},
    )
    assert capsys.readouterr().out == WEEK["body"]
    assert entry.main(["--scope", SCOPE, "report", "generate", "--period", "this"]) == 0
    assert send.call_args.args == (
        "POST",
        REPORTS + "/generate",
        {"scope": SCOPE, "period": "this"},
    )
    assert json.loads(capsys.readouterr().out) == WEEK
    assert send.call_count == 3


def test_draft_check_only_links_when_requested(
    send: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "private.md"
    text = "私有稿件 {{table:T-1}}\n25%"
    path.write_text(text, encoding="utf-8-sig")
    send.side_effect = [(200, ISSUES), (200, ISSUES), (403, {"error": text})]
    args = ["draft", "check", str(path)]
    assert entry.main(args) == 0
    assert send.call_args.args == ("POST", CHECK, {"scope": SCOPE, "text": text})
    assert json.loads(capsys.readouterr().out) == ISSUES
    assert entry.main([*args, "--doc-id", DOC]) == 0
    assert send.call_args.args == ("POST", CHECK, {"scope": SCOPE, "text": text, "doc_id": DOC})
    assert json.loads(capsys.readouterr().out) == ISSUES
    assert entry.main([*args, "--doc-id", DOC]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "403" in captured.err and "私有" not in captured.err
    path.write_bytes(b"\xff")
    assert entry.main(args) == 1
    assert "private" not in capsys.readouterr().err
    assert send.call_count == 3


def test_reject_malformed_inputs_locally_and_constrain_response_shape(send: Mock) -> None:
    client = sdk.connect(scope=SCOPE, transport=send)
    with pytest.raises(sdk.MantleError):
        client.report_generate("yesterday")
    with pytest.raises(sdk.MantleError):
        client.reports("tomorrow")
    with pytest.raises(sdk.MantleError):
        client.draft_check("x" * 262145)
    with pytest.raises(sdk.MantleError):
        client.draft_check("ok", doc_id="oops")
    send.assert_not_called()
    send.return_value = (200, {"warnings": [1], "materials": []})
    with pytest.raises(sdk.MantleError, match="Invalid draft"):
        client.draft_check("ok")


def test_document_commands(send: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    at = f"/v1/documents/{DOC}/text"
    page = {"items": [{"id": DOC}], "next_cursor": DOC}
    send.side_effect = [(200, page), (200, {"items": [], "next_cursor": None})]
    assert entry.main(["document", "list"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"id": DOC}]
    query = urlencode({"scope_id": SCOPE, "cursor": DOC})
    assert send.call_args.args == ("GET", "/v1/documents?" + query, None)

    send.side_effect = [(200, {"seq": 3, "text": "# 草稿\n"})]
    assert entry.main(["document", "show", DOC]) == 0
    assert capsys.readouterr().out == "# 草稿\n"
    assert send.call_args.args == ("GET", at, None)
    send.side_effect = [(200, {"seq": 3, "text": None})]
    assert entry.main(["document", "show", DOC]) == 1

    path = tmp_path / "paper.md"
    path.write_text("# 新稿\n", encoding="utf-8")
    send.side_effect = [(201, {"id": DOC}), (200, {"seq": 4}), (409, {"error": {}})]
    assert entry.main(["document", "create", "论文草稿", str(path)]) == 0
    body = {"scope_id": SCOPE, "name": "论文草稿", "format": "markdown", "text": "# 新稿\n"}
    assert send.call_args.args == ("POST", "/v1/documents", body)
    write = ["document", "write", DOC, str(path), "--seq", "3"]
    assert entry.main(write) == 0
    assert send.call_args.args == ("PUT", at, {"seq": 3, "text": "# 新稿\n"})
    # Someone else changed it in between: refused, never overwritten.
    assert entry.main(write) == 1

    path.write_text("x" * 200_001, encoding="utf-8")
    calls = send.call_count
    assert entry.main(["document", "create", "太长", str(path)]) == 1
    assert send.call_count == calls
