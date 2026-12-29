"""Offline SDK and module command contracts for the 0078 experiment record API."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

SCOPE = f"user:{UUID(int=5)}/domain:research/project:lab"
IDEA, PARENT, V, ASSET, KEY = (str(UUID(int=i)) for i in range(1, 6))
ROOT = "/v1/research"
IDEA_PATH = f"{ROOT}/ideas/{IDEA}"
VARIANT_PATH = f"{ROOT}/variants/{V}"
TEMPLATE = ROOT + "/record-template?" + urlencode({"scope": SCOPE})
CONFIG = {"model": {"layers": 3}}
SPEC = {"metrics": [{"key": "val/acc"}], "primary": "val/acc"}
NOTES = {
    "rationale": "旧曲线尚未收敛",
    "expect": {"val/acc": "up"},
    "decided_from": [{"kind": "finding", "id": ASSET}],
}
RECORD = {"idea": {"id": IDEA}, "variant": V, "lineage": [{"id": V}]}
OVERRIDES = {"model": {"layers": 4, "dropout": None}}


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> Mock:
    transport = Mock()
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=transport))
    return transport


@pytest.mark.parametrize(
    ("argv", "method", "path", "body", "reply"),
    [
        (["show", IDEA], "GET", IDEA_PATH + "/record", None, RECORD),
        (
            ["show", IDEA, "--variant-id", V],
            "GET",
            IDEA_PATH + "/record?variant_id=" + V,
            None,
            RECORD,
        ),
        (
            ["config", V],
            "GET",
            VARIANT_PATH + "/config",
            None,
            {"config": CONFIG, "set_in": {"model.layers": "base"}},
        ),
        (["inherit", V], "POST", VARIANT_PATH + "/inherit", {}, {"id": V, "overrides": OVERRIDES}),
        (["template"], "GET", TEMPLATE, None, {"spec": {}, "version": None}),
        (
            ["attach", "idea", IDEA, ASSET],
            "POST",
            IDEA_PATH + "/attachments",
            {"asset_id": ASSET},
            {"id": KEY},
        ),
        (
            ["attach", "variant", V, ASSET],
            "POST",
            VARIANT_PATH + "/attachments",
            {"asset_id": ASSET},
            {"id": KEY},
        ),
        (["board", IDEA], "POST", IDEA_PATH + "/record/board", {}, {"id": KEY, "name": "已有想法"}),
        (
            ["board", IDEA, "--name", "实验对比"],
            "POST",
            IDEA_PATH + "/record/board",
            {"name": "实验对比"},
            {"id": KEY, "name": "实验对比"},
        ),
        (
            ["freeze", IDEA, "table"],
            "POST",
            IDEA_PATH + "/record/freeze",
            {"kind": "table"},
            {"id": KEY, "code": "T-03", "cite": "[[T-03]]"},
        ),
        (
            ["freeze", IDEA, "figure", "--variant-id", V],
            "POST",
            IDEA_PATH + "/record/freeze",
            {"kind": "figure", "variant_id": V},
            {"id": KEY, "code": "G-12", "cite": "[[G-12]]"},
        ),
    ],
)
def test_record_commands(
    send: Mock,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    method: str,
    path: str,
    body: Any,
    reply: Any,
) -> None:
    send.return_value = (201 if method == "POST" else 200, reply)
    assert entry.main(["record", *argv]) == 0
    send.assert_called_once_with(method, path, body)
    assert json.loads(capsys.readouterr().out) == reply


def test_derive_preserves_overrides_and_full_config_and_old_copy_route(
    send: Mock, tmp_path: Path
) -> None:
    config, notes = tmp_path / "config.json", tmp_path / "notes.json"
    config.write_text(json.dumps(OVERRIDES))
    notes.write_text(json.dumps(NOTES, ensure_ascii=False), encoding="utf-8-sig")
    send.return_value = (201, {"id": V, "slug": "v2", "overrides": OVERRIDES})
    base = {
        "idea_id": IDEA,
        "parent_id": PARENT,
        "slug": "v2",
        "title": "新变体",
        "change_summary": "层数",
    }
    assert (
        entry.main(
            [
                "record",
                "derive",
                IDEA,
                PARENT,
                "v2",
                "新变体",
                "--change",
                "层数",
                "--overrides",
                str(config),
                "--notes",
                str(notes),
            ]
        )
        == 0
    )
    send.assert_called_once_with(
        "POST", ROOT + "/variants/derive", {**base, **NOTES, "overrides": OVERRIDES}
    )
    client = sdk.connect(transport=send)
    client.record_derive(IDEA, PARENT, "v2", "新变体", change="层数", config=CONFIG)
    assert send.call_args.args == ("POST", ROOT + "/variants/derive", {**base, "config": CONFIG})
    send.side_effect = [(200, {"idea_id": IDEA}), (200, {"variant_id": PARENT}), (201, {"id": V})]
    client.variant_derive("idea", "v2", "新变体", parent="v1", change="层数")
    assert send.call_args.args == ("POST", ROOT + "/variants", base)
    # Made on a variant of another idea.
    send.reset_mock()
    send.side_effect = [(200, {"idea_id": IDEA}), (200, {"variant_id": PARENT}), (201, {"id": V})]
    client.variant_derive("idea", "v2", "新变体", parent="other/v1", change="层数")
    assert "ref=other%2Fv1" in send.call_args_list[1].args[1]
    assert send.call_args.args == ("POST", ROOT + "/variants", base)


@pytest.mark.parametrize(
    ("parent", "sent"), [("other/v1", {"parent_id": PARENT}), ("none", {"clear_parent": True})]
)
def test_the_start_of_a_variant_can_be_put_right(
    parent: str, sent: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    send = Mock(side_effect=[(200, {"variant_id": PARENT})] * ("/" in parent) + [(200, {"id": V})])
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    assert cli.main(["variant", "update", V, "--version", "3", "--parent", parent]) == 0
    assert send.call_args.args == ("PATCH", ROOT + "/variants/" + V, {"version": 3, **sent})


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], TEMPLATE),
        (["--idea-id", IDEA], IDEA_PATH + "/record-template"),
        (["--variant-id", V], VARIANT_PATH + "/record-template"),
    ],
)
def test_template_targets_preserve_version(
    send: Mock, tmp_path: Path, args: list[str], expected: str
) -> None:
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(SPEC))
    send.return_value = (200, {"spec": SPEC, "version": 3})
    assert (
        entry.main(["--scope", SCOPE, "record", "set-template", str(path), "--version", "2", *args])
        == 0
    )
    send.assert_called_once_with("PUT", expected, {"spec": SPEC, "version": 2})


def test_notes_only_post_supplied_fields_and_never_retry_a_conflict(
    send: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "analysis.json"
    patch = {"analysis": "保留全部条件", "expect": {}}
    path.write_text(json.dumps(patch))
    send.side_effect = [
        (200, {"notes": patch, "version": 4}),
        (409, {"error": {"message": "private-reason", "details": patch}}),
    ]
    args = ["record", "notes", V, str(path), "--version", "3"]
    assert entry.main(args) == 0
    send.assert_called_once_with("PUT", VARIANT_PATH + "/notes", {**patch, "version": 3})
    assert json.loads(capsys.readouterr().out) == {"notes": patch, "version": 4}
    assert entry.main(args) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "409" in captured.err
    assert "保留" not in captured.err and "private-reason" not in captured.err
    assert send.call_count == 2


def test_discussion_is_an_offline_draft_without_server_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    connect = Mock(side_effect=AssertionError("must not connect"))
    monkeypatch.setattr(cli, "connect", connect)
    question = tmp_path / "question.txt"
    question.write_text("对比控制组", encoding="utf-8-sig")
    args = [
        "record",
        "discuss",
        IDEA,
        "--bot-id",
        ASSET,
        "--conversation-id",
        KEY,
        "--variant-id",
        V,
        "--question-file",
        str(question),
    ]
    assert entry.main(args) == 0
    assert json.loads(capsys.readouterr().out) == {
        "sent": False,
        "requires_owner_confirmation": True,
        "bot_id": ASSET,
        "idea_id": IDEA,
        "variant_id": V,
        "conversation_id": KEY,
        "question": "对比控制组",
    }
    question.write_text("private" * 400)
    assert entry.main(args) == 1
    assert "private" not in capsys.readouterr().err
    question.unlink()
    assert entry.main(args) == 1
    assert "question.txt" not in capsys.readouterr().err
    connect.assert_not_called()


def test_bad_inputs_fail_locally_and_do_not_disclose_private_values(send: Mock) -> None:
    client = sdk.connect(scope=SCOPE, transport=send)
    for call in (
        lambda: client.record("../private"),
        lambda: client.record(IDEA, variant_id="private?key"),
        lambda: client.variant_inherit("private"),
        lambda: client.record_template(scope="private"),
        lambda: client.record_set_template(SPEC, idea_id=IDEA, variant_id=V),
        lambda: client.record_set_template({"private": True}),
        lambda: client.record_derive(
            IDEA, PARENT, "v", "title", config=CONFIG, overrides=OVERRIDES
        ),
        lambda: client.record_derive(
            IDEA, PARENT, "v", "title", config={"parameters": [{"api_key": "private"}]}
        ),
        lambda: client.record_derive(IDEA, PARENT, "v", "title", overrides={"rate": float("nan")}),
        lambda: client.record_derive(IDEA, PARENT, "v", "title", notes={"analysis": "private"}),
        lambda: client.record_notes(V, {"analysis": "private"}, version=0),
        lambda: client.record_notes(V, {"version": 1}),
        lambda: client.record_notes(V, {"decided_from": [{"kind": "doc", "key": "private"}]}),
        lambda: client.record_notes(V, {"decided_from": [{"kind": "doc", "id": "private"}]}),
        lambda: client.record_notes(V, {"decided_from": [{"kind": "other", "id": ASSET}]}),
        lambda: client.record_notes(V, {"expect": {"score": "private"}}),
        lambda: client.record_attach("private", V, ASSET),
        lambda: client.record_freeze(IDEA, "private"),
        lambda: client.record_discussion_draft(IDEA, " ", bot_id=ASSET, conversation_id=KEY),
    ):
        with pytest.raises(sdk.MantleError) as exc:
            call()
        assert "private" not in str(exc.value)
    send.assert_not_called()


@pytest.mark.parametrize(
    ("argv", "reply"),
    [
        (["show", IDEA], {**RECORD, "idea": {"id": PARENT}}),
        (["show", IDEA, "--variant-id", PARENT], RECORD),
        (["config", V], {"config": CONFIG}),
        (["inherit", V], {"id": PARENT, "overrides": OVERRIDES}),
        (["template"], {"spec": {}, "version": False}),
        (["board", IDEA], {"id": "private", "name": "private"}),
        (["freeze", IDEA, "table"], {"id": KEY, "code": "G-1", "cite": "[[G-1]]"}),
        (["freeze", IDEA, "table"], {"id": KEY, "code": "T-1", "cite": "[[T-2]]"}),
    ],
)
def test_mismatched_record_response_is_not_printed(
    send: Mock,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    reply: dict[str, Any],
) -> None:
    send.return_value = (200, reply)
    assert entry.main(["record", *argv]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "private" not in captured.err
    assert send.call_count == 1


@pytest.mark.parametrize(
    ("flag", "target", "path"), [("--idea-id", IDEA, IDEA_PATH), ("--variant-id", V, VARIANT_PATH)]
)
def test_read_unmerged_record_target(send, capsys, flag, target, path):
    row = {"scope_id": SCOPE, "subject_id": target, "spec": SPEC, "notes": {}, "version": 2}
    send.return_value = 200, row
    assert entry.main(["record", "template", flag, target]) == 0
    send.assert_called_once_with(
        "GET", path + "/record-template?" + urlencode({"scope": SCOPE}), None
    )
    assert json.loads(capsys.readouterr().out) == row


def test_record_initial_write_is_explicit(send, tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(SPEC))
    send.return_value = 200, {"spec": SPEC, "version": 1}
    assert (
        entry.main(["record", "set-template", str(path), "--idea-id", IDEA, "--create-only"]) == 0
    )
    send.assert_called_once_with(
        "PUT", IDEA_PATH + "/record-template", {"spec": SPEC, "create_only": True}
    )
    send.reset_mock()
    path.write_text(json.dumps({"analysis": "initial"}))
    send.return_value = 200, {"notes": {"analysis": "initial"}, "version": 1}
    assert entry.main(["record", "notes", V, str(path), "--create-only"]) == 0
    send.assert_called_once_with(
        "PUT", VARIANT_PATH + "/notes", {"analysis": "initial", "create_only": True}
    )


def test_record_target_and_version_must_be_unambiguous(send):
    client = sdk.connect(scope=SCOPE, transport=send)
    with pytest.raises(sdk.MantleError):
        client.record_template(idea_id=IDEA, variant_id=V)
    with pytest.raises(sdk.MantleError):
        client.record_set_template(SPEC, create_only=True, version=1)
    with pytest.raises(sdk.MantleError):
        client.record_notes(V, NOTES, create_only=True, version=1)
    send.assert_not_called()
    for change in (
        {"scope_id": SCOPE + "-other"},
        {"subject_id": PARENT},
        {"notes": []},
        {"version": None},
        {"version": True},
    ):
        send.return_value = (
            200,
            {"scope_id": SCOPE, "subject_id": V, "spec": SPEC, "notes": {}, "version": 1, **change},
        )
        with pytest.raises(sdk.MantleError):
            client.record_template(variant_id=V)


def test_texts_are_changed_from_files_at_the_version_that_was_read(send, capsys, tmp_path):
    text = tmp_path / "origin.md"
    text.write_text("## 现象\n尾部召回低", encoding="utf-8")
    send.return_value = 200, {"id": IDEA, "version": 3}
    argv = ["idea", "update", IDEA, "--version", "2", "--origin-file", str(text), "--tag", "ssg"]
    assert entry.main(argv) == 0
    send.assert_called_once_with(
        "PATCH", IDEA_PATH, {"version": 2, "origin": "## 现象\n尾部召回低", "tags": ["ssg"]}
    )
    send.reset_mock()
    argv = ["variant", "update", V, "--version", "1", "--result-file", str(text)]
    assert entry.main([*argv, "--status", "done"]) == 0
    send.assert_called_once_with(
        "PATCH",
        VARIANT_PATH,
        {"version": 1, "result_summary": "## 现象\n尾部召回低", "status": "done"},
    )
    send.reset_mock()
    capsys.readouterr()
    assert entry.main(["idea", "update", IDEA, "--version", "2"]) == 1
    missing = str(tmp_path / "none.md")
    assert entry.main(["idea", "update", IDEA, "--version", "2", "--origin-file", missing]) == 1
    assert "none.md" not in capsys.readouterr().err
    send.assert_not_called()


def test_the_client_lets_through_what_the_server_stores() -> None:
    """A setting only the server knows would make every bot fail to write the template back."""
    from mantle_sdk._records import _SPEC, spec_body

    from mantle.substrate.research_records_protocol import SPEC_KEYS

    assert SPEC_KEYS == _SPEC
    assert spec_body({"score": {"order": ["zero-shot"]}}) == {"score": {"order": ["zero-shot"]}}
