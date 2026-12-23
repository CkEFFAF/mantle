"""Offline transport and CLI checks for a read-only project audit page."""

import json
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

OWNER = str(UUID(int=1))
SCOPE = f"user:{OWNER}/domain:lab/project:vision"
ACTION = {
    "id": str(UUID(int=2)),
    "target_id": str(UUID(int=3)),
    "target_owner_id": OWNER,
    "scope_id": SCOPE,
    "actor": "bot",
    "actor_id": str(UUID(int=4)),
    "run_id": None,
    "action": "research.claim.check",
    "created_at": "2026-01-01T00:00:00Z",
    "before_version": 1,
    "after_version": 2,
    "sensitive": False,
    "undoable": True,
    "undone_at": None,
}
CURSOR = f"2026-01-01T00:00:00+00:00|{ACTION['id']}"
PAGE = {"items": [ACTION], "next_cursor": CURSOR}


def test_project_audit_sdk_and_cli_are_get_only(monkeypatch, capsys):
    send = Mock(side_effect=[(200, PAGE), (200, {"items": [], "next_cursor": None})])
    client = sdk.connect(scope=SCOPE, transport=send)
    monkeypatch.setattr(cli, "connect", lambda scope: client)
    assert entry.main(["audit", "list", "--actor", "bot", "--limit", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == PAGE
    params = {"scope": SCOPE, "actor": "bot", "limit": 1}
    assert send.call_args.args == ("GET", "/v1/research/actions?" + urlencode(params), None)
    assert client.actions(actor="bot", cursor=CURSOR, limit=1) == {"items": [], "next_cursor": None}
    params = {"scope": SCOPE, "actor": "bot", "cursor": CURSOR, "limit": 1}
    assert send.call_args.args == ("GET", "/v1/research/actions?" + urlencode(params), None)
    assert send.call_count == 2


def test_audit_fails_closed_on_invalid_filters_and_response():
    send = Mock()
    client = sdk.connect(scope=SCOPE, transport=send)
    for args in ({"actor": "writer"}, {"limit": 0}, {"limit": True}, {"cursor": "x" * 97}):
        with pytest.raises(sdk.MantleError):
            client.actions(**args)
    send.assert_not_called()
    for invalid in (
        {"scope_id": SCOPE + "-other"},
        {"target_owner_id": str(UUID(int=99))},
        {"actor": "system"},
        {"action": "memory.add"},
        {"inverse": {"text": "secret"}},
        {"undone_at": "2026-01-02T00:00:00Z"},
    ):
        send.return_value = (200, {"items": [ACTION | invalid], "next_cursor": None})
        with pytest.raises(sdk.MantleError, match="Invalid research action"):
            client.actions(actor="bot")


def test_cli_does_not_echo_unexpected_data_or_mutate(monkeypatch, capsys):
    send = Mock(return_value=(200, PAGE | {"private": "secret"}))
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    assert entry.main(["--scope", SCOPE, "audit", "list"]) == 1
    out, err = capsys.readouterr()
    assert not out and "Invalid research audit page" in err and "secret" not in err
    with pytest.raises(SystemExit):
        entry.main(["audit", "undo", ACTION["id"]])
    send.assert_called_once()
