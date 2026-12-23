"""Read-only diagnosis transport and CLI dispatch, entirely offline."""

import json
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entrypoint
import mantle_sdk._cli as _cli
import mantle_sdk._supervise as _supervise
import pytest

SCOPE = f"user:{UUID(int=100)}/domain:research/project:test"
RUN = str(UUID(int=101))
PATH = "/v1/research/auto/diagnoses?"
DRAFT = {
    "diagnosis": "Review memory use.",
    "confidence": 0.6,
    "proposed_actions": ["stop_run", "requeue"],
    "verified": False,
}
ROW = {
    "task_id": str(UUID(int=102)),
    "event_id": str(UUID(int=103)),
    "run_id": RUN,
    "status": "done",
    "draft": DRAFT,
}


def test_client_keeps_project_scope_even_for_single_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MANTLE_SCOPE", raising=False)
    send = Mock(return_value=(200, [ROW]))
    client = sdk.connect(transport=send)
    with pytest.raises(sdk.MantleError, match="scope"):
        client.diagnoses(RUN)
    with pytest.raises(sdk.MantleError, match="UUID"):
        client.diagnoses("run&scope=other", scope=SCOPE)
    send.assert_not_called()
    assert client.diagnoses(RUN, scope=SCOPE) == [ROW]
    send.assert_called_once_with("GET", PATH + urlencode({"scope": SCOPE, "run_id": RUN}), None)


@pytest.mark.parametrize(
    "draft",
    [
        {**DRAFT, "verified": True},
        {**DRAFT, "verified": 0},
        {**DRAFT, "confidence": True},
        {**DRAFT, "confidence": 1.5},
        {**DRAFT, "proposed_actions": ["run_script"]},
        {**DRAFT, "proposed_actions": ["notify", "notify"]},
        {**DRAFT, "diagnosis": "x" * 301},
        {**DRAFT, "extra": "private"},
    ],
)
def test_suggestions_cannot_claim_verified_status_or_add_commands(draft: dict[str, object]) -> None:
    send = Mock(return_value=(200, [{**ROW, "draft": draft}]))
    with pytest.raises(sdk.MantleError, match="Invalid diagnosis draft"):
        sdk.connect(scope=SCOPE, transport=send).diagnoses()
    assert send.call_count == 1


def test_client_refuses_unrelated_result_and_malformed_list() -> None:
    send = Mock(side_effect=[(200, [ROW]), (200, {"error": "private"}), (200, [])])
    client = sdk.connect(scope=SCOPE, transport=send)
    with pytest.raises(sdk.MantleError, match="Unexpected diagnosis run"):
        client.diagnoses(str(UUID(int=123)))
    with pytest.raises(sdk.MantleError, match="list"):
        client.diagnoses()
    assert client.diagnoses() == []


def test_module_routes_diagnoses_to_get_only_and_hides_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    waiting = {**ROW, "status": "waiting", "run_id": None, "draft": None}
    send = Mock(side_effect=[(200, [waiting]), (200, [ROW]), (404, {"error": "private"})])
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    supervise = Mock(side_effect=AssertionError("Unexpected launch"))
    monkeypatch.setattr(_supervise, "main", supervise)
    assert entrypoint.main(["run", "diagnoses"]) == 0
    assert json.loads(capsys.readouterr().out) == [waiting]
    assert send.call_args.args == ("GET", PATH + urlencode({"scope": SCOPE}), None)
    assert entrypoint.main(["--scope", SCOPE, "run", "diagnoses", "--run", RUN]) == 0
    assert json.loads(capsys.readouterr().out) == [ROW]
    assert send.call_args.args == ("GET", PATH + urlencode({"scope": SCOPE, "run_id": RUN}), None)
    assert entrypoint.main(["run", "diagnoses"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "404" in captured.err
    assert "private" not in captured.err and SCOPE not in captured.err
    assert send.call_count == 3
    supervise.assert_not_called()
