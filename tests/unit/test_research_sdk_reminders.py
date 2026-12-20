"""Research tokens may read a Bot's reminder metadata, never its notes or decisions."""

import json
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

SCOPE = f"user:{UUID(int=5)}/domain:research/project:lab"
BOT = str(UUID(int=7))
SUMMARY = {
    "id": str(UUID(int=6)),
    "scope_id": SCOPE,
    "bot_id": BOT,
    "run_id": str(UUID(int=8)),
    "created_at": "2026-01-01T00:00:00Z",
    "due_at": "2026-01-01T10:00:00+08:00",
    "status": "pending",
    "version": 1,
    "task_id": None,
}


def test_client_and_cli_pin_project_and_bot(monkeypatch, capsys):
    rows = [SUMMARY]
    for idx, status in enumerate(
        ("scheduled", "cancelled", "dispatched", "budget_exceeded", "failed")
    ):
        rows.append(
            dict(
                SUMMARY,
                id=str(UUID(int=idx + 100)),
                status=status,
                version=2 if status == "scheduled" else 3,
                task_id=str(UUID(int=18)) if status == "dispatched" else None,
            )
        )
    send = Mock(return_value=(200, rows))
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    assert entry.main(["reminder", "list", "--bot", BOT]) == 0
    assert json.loads(capsys.readouterr().out) == rows
    query = urlencode({"scope": SCOPE, "bot_id": BOT})
    send.assert_called_once_with("GET", "/v1/research/reminders?" + query, None)
    assert sdk.connect(scope=SCOPE + "-other", transport=send).reminders(BOT, scope=SCOPE) == rows
    assert send.call_args.args == ("GET", "/v1/research/reminders?" + query, None)


def test_client_rejects_unrelated_or_malformed_reminders():
    send = Mock()
    client = sdk.connect(scope=SCOPE, transport=send)
    with pytest.raises(sdk.MantleError):
        client.reminders("../decide")
    send.assert_not_called()
    for bad in (
        {"scope_id": SCOPE + "-other"},
        {"bot_id": str(UUID(int=11))},
        {"run_id": "not a UUID"},
        {"id": None},
        {"status": "other"},
        {"status": "dispatched"},
        {"task_id": str(UUID(int=12))},
        {"task_id": "bad", "status": "dispatched"},
        {"created_at": None},
        {"due_at": "2026-01-01T10:00:00"},
        {"due_at": "tomorrow"},
        {"version": True},
    ):
        send.return_value = (200, [SUMMARY | bad])
        with pytest.raises(sdk.MantleError):
            client.reminders(BOT)
    send.return_value = (200, [SUMMARY] * 101)
    with pytest.raises(sdk.MantleError):
        client.reminders(BOT)


def test_cli_rejects_browser_data_and_writes(monkeypatch, capsys):
    send = Mock()
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=SCOPE, transport=send))
    for field in ("note", "context_refs", "task_status", "advice"):
        send.return_value = (200, [SUMMARY | {field: "private text"}])
        assert entry.main(["reminder", "list", "--bot", BOT]) == 1
        out, err = capsys.readouterr()
        assert not out and "private text" not in err and "Invalid reminder" in err
    for action in ("confirm", "cancel"):
        with pytest.raises(SystemExit):
            entry.main(["reminder", action, "--bot", BOT])
    assert send.call_count == 4 and all(call.args[0] == "GET" for call in send.call_args_list)
