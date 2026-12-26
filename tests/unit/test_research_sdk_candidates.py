"""The Python client and CLI only expose project candidate summaries."""

import json
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

SCOPE = f"user:{UUID(int=5)}/project:lab"
KEY = str(UUID(int=6))
ROOT = "/v1/research/candidates"
SUMMARY = {
    "id": KEY,
    "scope_id": SCOPE,
    "bot_id": str(UUID(int=7)),
    "run_id": str(UUID(int=8)),
    "tool": "research.test_eval.request",
    "created_at": "2026-01-01T00:00:00Z",
    "status": "pending",
    "version": 1,
    "decided_at": None,
}


@pytest.mark.parametrize("status", ["pending", "accepted", "rejected"])
def test_candidate_filters_and_show(monkeypatch, capsys, status):
    summary = {**SUMMARY, "target": "test_eval"}
    if status != "pending":
        summary.update(status=status, decided_at="2026-01-03T00:00:00Z", version=2)
    send = Mock(side_effect=[(200, [summary]), (200, summary)])
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    assert entry.main(["candidate", "list", "--status", status]) == 0
    assert json.loads(capsys.readouterr().out) == [summary]
    query = urlencode({"scope": SCOPE, "status": status})
    assert send.call_args.args == ("GET", ROOT + "?" + query, None)
    assert entry.main(["--scope", SCOPE, "candidate", "show", KEY]) == 0
    assert json.loads(capsys.readouterr().out) == summary
    assert send.call_args.args == ("GET", f"{ROOT}/{KEY}?" + urlencode({"scope": SCOPE}), None)
    assert send.call_count == 2


def test_client_validates_scope_target_status_and_version():
    send = Mock()
    client = sdk.connect(scope=SCOPE, transport=send)
    with pytest.raises(sdk.MantleError):
        client.candidate("../decide")
    with pytest.raises(sdk.MantleError):
        client.candidates(status="sentinel")
    send.assert_not_called()
    for bad in (
        {"scope_id": SCOPE + "-other"},
        {"id": str(UUID(int=99))},
        {"bot_id": "bad"},
        {"tool": "memory.write"},
        {"version": True},
        {"target": 5},
        {"proposal": {}},
        {"status": "accepted"},
        {"decided_at": "yesterday"},
    ):
        send.return_value = (200, SUMMARY | bad)
        with pytest.raises(sdk.MantleError):
            client.candidate(KEY)
    send.return_value = (200, [SUMMARY])
    with pytest.raises(sdk.MantleError):
        client.candidates(status="rejected")


def test_reject_proposals_and_decision_attempts_without_printing_private_text(monkeypatch, capsys):
    row = SUMMARY | {"proposal": {"note": "secret note"}}
    send = Mock(side_effect=[(200, [row]), (200, row)])
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=SCOPE, transport=send))
    for args in (["list"], ["show", KEY]):
        assert entry.main(["candidate", *args]) == 1
        out, err = capsys.readouterr()
        assert not out and "secret note" not in err and "Invalid research candidate" in err
    with pytest.raises(SystemExit):
        entry.main(["candidate", "decide", KEY])
    assert send.call_count == 2 and all(call.args[0] == "GET" for call in send.call_args_list)
