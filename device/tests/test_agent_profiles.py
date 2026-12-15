import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from mantle_device.acp import set_agent
from mantle_device.agents import catalog, runner
from mantle_device.agents.workspace import Workspace
from mantle_device.files import OperationError
from mantle_device.operations import _stop


def test_inventory_exposes_no_local_command_or_credentials(tmp_path: Path) -> None:
    set_agent(tmp_path, "editor", [sys.executable, "private-argument"])
    catalog.configure(tmp_path, "editor", "cli", "none")
    assert catalog.profile(tmp_path, "editor").delivery == "branch"
    inventory = catalog.detect(tmp_path)
    assert "private-argument" not in str(inventory)
    assert "editor" in str(inventory)
    assert not runner.usage({"input_tokens": True, "output_tokens": -1, "key": "hidden"})


async def test_cli_reports_bounded_text_and_usage_without_shell(tmp_path: Path) -> None:
    script = 'import json,sys; print(json.dumps({"text":sys.stdin.read().strip(),"usage":{"input_tokens":7,"unknown":"private"}}))'
    emit = AsyncMock()
    reply = await runner.run(
        [sys.executable, "-c", script],
        tmp_path,
        "text $(echo never)",
        emit,
        10,
        terminal=False,
        stop=_stop,
    )
    assert reply["text"] == "text $(echo never)" and reply["usage"] == {"input_tokens": 7}
    emit.assert_awaited_once()
    assert "private" not in str(emit.await_args)


async def test_worktree_binds_the_session_and_retains_reviewable_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mantle_device.agents import workspace

    repo = tmp_path / "repo"
    repo.mkdir()
    key = "e" * 32
    directory = tmp_path / "settings"
    with pytest.raises(OperationError):
        await Workspace.prepare(directory, repo, "bad/id", "branch")

    async def fake_git(cwd, *args, output=False):
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return str(repo).encode()
        if args[0] == "rev-parse":
            return b"a" * 40
        if args[0] == "worktree":
            assert args[1:4] == ("add", "-b", "mantle/" + key)
            Path(args[4]).mkdir()
        if args[0] == "branch":
            return ("mantle/" + key).encode()
        return b"diff" if output else b""

    monkeypatch.setattr(workspace, "_git", fake_git)
    tree = await Workspace.prepare(directory, repo, key, "patch")
    assert tree.inside("file") == tree.root / "file"
    for outside in ("../other", ".git", str(repo)):
        with pytest.raises(OperationError):
            tree.inside(outside)
    report = await tree.finish()
    assert (tree.root.parent / report["patch"]).read_bytes() == b"diff"
    from hashlib import sha256

    assert report["patch_sha256"] == sha256(b"diff").hexdigest()
    with pytest.raises(OperationError):
        await Workspace.prepare(directory, repo, key, "patch")


async def test_cli_denies_old_grants_and_uses_all_of_the_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import asynccontextmanager

    from mantle_device.agents import sandbox
    from mantle_device.files import set_allowed
    from mantle_device.operations import Operations

    image = "local/editor@sha256:" + "d" * 64
    repo = tmp_path / "project"
    repo.mkdir()
    root = tmp_path / "isolated"
    root.mkdir()
    set_allowed(tmp_path, [repo])
    set_agent(tmp_path, "editor", [image])
    catalog.configure(tmp_path, "editor", "cli", "branch")
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    workspace = AsyncMock()
    workspace.root = root
    workspace.finish.return_value = {}
    prepare = AsyncMock(return_value=workspace)
    monkeypatch.setattr(Workspace, "prepare", prepare)
    ops = Operations(tmp_path)
    args = {
        "allowed_root": str(repo),
        "cwd": str(repo),
        "agent": "editor",
        "session_key": "f" * 32,
        "session_id": "old",
        "prompt": "delta",
        "fallback_prompt": "full",
        "brief": "partial",
        "fallback_brief": "all",
    }
    for extra in (
        {},
        {"expected_tier": "acp", "allowed_actions": sandbox.ACTIONS},
        {"expected_tier": "cli", "allowed_actions": ["workspace.write", "reply"]},
    ):
        reason = "inventory" if extra.get("expected_tier") == "acp" else "task approval"
        with pytest.raises(OperationError, match=reason):
            await ops.agent({**args, **extra}, AsyncMock(), AsyncMock())
    prepare.assert_not_awaited()
    assert not sandbox.supported(["unrestricted-on-host"])

    @asynccontextmanager
    async def isolated(command, folder):
        yield sandbox.argv(command, folder, "offline")

    monkeypatch.setattr(sandbox, "isolated", isolated)
    run = AsyncMock(return_value={"text": "ok"})
    monkeypatch.setattr(runner, "run", run)
    await ops.agent(
        {**args, "expected_tier": "cli", "allowed_actions": sandbox.ACTIONS},
        AsyncMock(),
        AsyncMock(),
    )
    argv, cwd, prompt = run.await_args.args[:3]
    assert cwd == root and prompt == "all\nfull"
    assert {"--network=none", "--read-only", "--cap-drop=ALL", "--pull=never", image} <= set(argv)
    assert ",dst=/workspace,readonly," in argv[argv.index("--mount") + 1]


def test_patch_reader_requires_a_regular_single_link_file_matching_session_and_digest(tmp_path):
    import base64
    from hashlib import sha256

    from mantle_device.agents import patch

    key = "1" * 32
    root = tmp_path / "worktrees"
    root.mkdir()
    file = root / (key + ".patch")
    data = b"a" * patch.CHUNK + b"extra bytes"
    file.write_bytes(data)
    args = {"session_key": key, "sha256": sha256(data).hexdigest(), "offset": 0}
    assert base64.b64decode(patch.read(tmp_path, args)["data"]) == data[: patch.CHUNK]
    assert (
        base64.b64decode(patch.read(tmp_path, {**args, "offset": patch.CHUNK})["data"])
        == data[patch.CHUNK :]
    )
    for bad in (
        {"offset": 1},
        {"offset": True},
        {"session_key": "../other"},
        {"path": str(file)},
        {"sha256": "0" * 64},
    ):
        with pytest.raises(OperationError):
            patch.read(tmp_path, {**args, **bad})
    second = root / "another"
    second.hardlink_to(file)
    with pytest.raises(OperationError):
        patch.read(tmp_path, args)
    file.unlink()
    file.write_bytes(b"changed")
    with pytest.raises(OperationError):
        patch.read(tmp_path, args)


async def test_verified_patch_over_v4_uses_negotiated_session_and_bounded_chunks(tmp_path):
    import base64
    from hashlib import sha256
    from uuid import UUID

    from mantle_device.agents import patch
    from mantle_device.connection import _invoke, _Wire
    from mantle_device.operations import Operations
    from mantle_protocol import (
        MAX_FRAME_BYTES,
        InvokeFrame,
        InvokePayload,
        ResultFrame,
        decode_frame,
    )

    key = UUID(int=10702)
    data = b"A" * patch.CHUNK + b"end"
    root = tmp_path / "worktrees"
    root.mkdir()
    (root / (key.hex + ".patch")).write_bytes(data)
    socket = AsyncMock()
    wire = _Wire(socket)
    ops = Operations(tmp_path)
    params = {"session_key": key.hex, "offset": 0, "sha256": sha256(data).hexdigest()}

    async def request(run, offset=0):
        frame = InvokeFrame(
            id=1,
            p=InvokePayload(
                op="agent.patch", args={**params, "offset": offset}, run_id=str(run), lease_epoch=0
            ),
        )
        await _invoke(wire, ops, frame)
        raw = socket.send.await_args.args[0]
        assert len(raw) < MAX_FRAME_BYTES
        response = decode_frame(raw)
        assert isinstance(response, ResultFrame)
        return response.p

    wire.negotiated = frozenset({"agents.v1"})
    assert not (await request(key)).ok
    wire.negotiated = frozenset(ops.features())
    assert not (await request(UUID(int=10703))).ok
    first = await request(key)
    second = await request(key, patch.CHUNK)
    assert first.ok and second.ok
    assert base64.b64decode(first.data["data"]) + base64.b64decode(second.data["data"]) == data


@pytest.mark.parametrize("change", ["link", "parent", "parallel"])
def test_patch_reader_checks_open_handles_and_serializes_device_access(
    tmp_path, monkeypatch, change
):
    from hashlib import sha256

    from mantle_device.agents import patch
    from mantle_device.files import Folder

    key = "a" * 32
    root = tmp_path / "worktrees"
    root.mkdir()
    file = root / (key + ".patch")
    file.write_bytes(b"diff")
    args = {"session_key": key, "sha256": sha256(b"diff").hexdigest(), "offset": 0}
    original = Folder.open
    attempts = []

    def change_during_open(folder, name, mode):
        attempts.append(name)
        if change == "link":
            (root / "alias").hardlink_to(file)
        elif change == "parent":
            # Windows disallows this rename while pinned. POSIX keeps the old fd.
            root.rename(tmp_path / "retired")
            root.mkdir()
            file.write_bytes(b"diff")
        else:
            with pytest.raises(OperationError, match="busy"):
                patch.read(tmp_path, args)
        return original(folder, name, mode)

    with monkeypatch.context() as scope:
        scope.setattr(Folder, "open", change_during_open)
        if change == "parallel":
            assert patch.read(tmp_path, args)["size"] == 4
        else:
            with pytest.raises(OperationError, match="unavailable"):
                patch.read(tmp_path, args)
    assert attempts == [file.name]
    if change == "link":
        (root / "alias").unlink()
    assert patch.read(tmp_path, args)["size"] == 4
