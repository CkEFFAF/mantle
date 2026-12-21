"""SDK pieces of the implement → run → report loop (m32 §4.18), with no network calls."""

from unittest.mock import Mock
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk._cli as cli
import pytest

SCOPE = f"user:{UUID(int=1)}/domain:research/project:lab"
VARIANT, REPO, CHAT, BOT = (str(UUID(int=n)) for n in (2, 3, 4, 5))
COMMIT = "a" * 40


def _client(replies):
    send = Mock(side_effect=lambda method, path, body: replies(method, path, body))
    return sdk.connect(scope=SCOPE, transport=send), send


def test_queue_submit_reports_back_to_the_agent_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    def replies(method, path, body):
        if path.startswith("/v1/research/resolve"):
            return 200, {"idea_id": str(UUID(int=9)), "variant_id": VARIANT, "config": {}}
        return 201, {"id": str(UUID(int=7)), **body}

    client, send = _client(replies)
    monkeypatch.delenv("MANTLE_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("MANTLE_BOT_ID", raising=False)
    plain = client.queue_submit("edge/v3", "python train.py", "/w", gpus=2)
    assert "reply_to" not in plain and plain["gpus"] == 2
    monkeypatch.setenv("MANTLE_CONVERSATION_ID", CHAT)
    monkeypatch.setenv("MANTLE_BOT_ID", BOT)
    replied = client.queue_submit("edge/v3", "python train.py", "/w")
    assert replied["reply_to"] == {"conversation_id": CHAT, "bot_id": BOT}
    explicit = client.queue_submit("edge/v3", "x", "/w", reply_to=(BOT, CHAT))
    assert explicit["reply_to"] == {"conversation_id": BOT, "bot_id": CHAT}


def test_code_ref_replaces_the_same_file_and_keeps_others() -> None:
    old = {"repo_id": REPO, "commit": COMMIT, "path": "models/net.py"}
    other = {"repo_id": REPO, "commit": COMMIT, "path": "train.py", "role": "impl"}

    def replies(method, path, body):
        if path.startswith("/v1/research/repos"):
            return 200, [{"id": REPO, "name": "core", "scope_id": SCOPE}]
        if method == "GET":
            return 200, {"id": VARIANT, "version": 4, "code_refs": [old, other]}
        return 200, body

    client, send = _client(replies)
    patched = client.variant_code_ref(
        VARIANT, "core", COMMIT, "models/net.py", lines=(3, 9), role="impl"
    )
    assert patched["version"] == 4
    assert patched["code_refs"] == [
        other,
        {
            "repo_id": REPO,
            "commit": COMMIT,
            "path": "models/net.py",
            "lines": [3, 9],
            "role": "impl",
        },
    ]
    with pytest.raises(sdk.MantleError):
        client.variant_code_ref(VARIANT, "core", COMMIT, "a.py", role="weights")


def test_cli_helpers_resolve_commits_and_line_ranges(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli._commit(COMMIT) == COMMIT
    assert cli._lines("3-9") == (3, 9)
    assert cli._lines("5") == (5, 5)
    assert cli._lines(None) is None
    with pytest.raises(sdk.MantleError):
        cli._lines("9-3")
    monkeypatch.chdir("/")
    with pytest.raises(sdk.MantleError):
        cli._commit("definitely-not-a-revision")


@pytest.mark.parametrize("option", ["--variant-id", "--variant"])
def test_record_show_accepts_the_report_command(option: str) -> None:
    args = cli._parser().parse_args(["record", "show", str(UUID(int=1)), option, VARIANT])
    assert args.variant_id == VARIANT
