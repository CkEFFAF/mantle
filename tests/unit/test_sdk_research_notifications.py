"""Project-filtered rule notices never expose arbitrary response bodies through the CLI."""

import json
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk._cli as cli
import pytest

SCOPE = f"user:{UUID(int=1)}/domain:research/project:lab"
NOTICE = {
    "scope_id": SCOPE,
    "at": "2026-12-20T10:00:00Z",
    "run_id": None,
    "rule_id": str(UUID(int=2)),
    "firing_id": str(UUID(int=3)),
    "text": "科研规则触发了通知",
}


def test_notifications_wire_and_read_only_cli(monkeypatch, capsys):
    send = Mock(return_value=(200, [NOTICE]))
    client = sdk.connect(scope=SCOPE, transport=send)
    monkeypatch.setattr(cli, "connect", lambda scope: client)
    assert cli.main(["run", "notices", "--days", "30"]) == 0
    assert json.loads(capsys.readouterr().out) == [NOTICE]
    send.assert_called_once_with(
        "GET", "/v1/research/auto/notifications?" + urlencode({"scope": SCOPE, "days": 30}), None
    )
    for days in (False, 0, 31, -1):
        with pytest.raises(sdk.MantleError):
            client.research_notifications(days=days)
    assert send.call_count == 1


@pytest.mark.parametrize(
    "items",
    [
        [NOTICE, NOTICE],
        [{**NOTICE, "scope_id": SCOPE + "2"}],
        [{**NOTICE, "text": "private-sentinel"}],
        [{**NOTICE, "body": "private-sentinel"}],
        [{**NOTICE, "run_id": "private-sentinel"}],
        [{**NOTICE, "firing_id": None}],
        [{**NOTICE, "rule_id": False}],
        [{**NOTICE, "at": "invalid"}],
        [{**NOTICE, "at": "2026-12-20"}],
    ],
)
def test_bad_notice_rows_do_not_reach_stdout(items, monkeypatch, capsys):
    client = sdk.connect(scope=SCOPE, transport=Mock(return_value=(200, items)))
    monkeypatch.setattr(cli, "connect", lambda scope: client)
    assert cli.main(["run", "notices"]) == 1
    captured = capsys.readouterr()
    assert not captured.out and "private-sentinel" not in captured.err
