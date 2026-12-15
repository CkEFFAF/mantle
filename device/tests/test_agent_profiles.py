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
