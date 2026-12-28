"""Machine settings and repositories of the code hub (m32 §4.18.1)."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import mantle_sdk as sdk
import pytest
from mantle_sdk import _cli, _machine, _worker

DEVICE = "01900000-0000-7000-8000-000000000001"


def _git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    return tmp_path


@pytest.fixture
def repo(home: Path) -> Path:
    """The device's clone of a repository that needs a folder and checks itself."""
    origin = home / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "config", "user.email", "t@example.invalid")
    _git(origin, "config", "user.name", "t")
    check = f"{sys.executable} -c \"import os; open(os.environ['DATA_DIR'] + '/seen', 'w')\""
    (origin / "mantle.json").write_text(json.dumps({"needs": {"DATA_DIR": "dir"}, "check": check}))
    (origin / "sub").mkdir()
    (origin / "sub" / "x").write_text("x")
    _git(origin, "add", ".")
    _git(origin, "commit", "-qm", "one")
    clone = home / "data" / "mantle-code" / "demo"
    clone.parent.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    return clone


def test_repository_settings_win_and_path_comes_first() -> None:
    _machine.save(None, {"A": "all", "B": "all"}, ["/common/bin"])
    _machine.save("demo", {"B": "demo", "C": "~/x"}, ["/demo/bin"])
    env = _machine.run_env("demo", {"PATH": "/usr/bin", "A": "old"})
    assert (env["A"], env["B"], env["C"]) == ("all", "demo", os.path.expanduser("~/x"))
    assert env["PATH"].split(os.pathsep) == ["/demo/bin", "/common/bin", "/usr/bin"]
    assert "C" not in _machine.run_env("other", {"PATH": ""})
    _machine.save("demo", {"B": None})
    assert _machine.run_env("demo", {})["B"] == "all"
    assert (_machine.folder() / "machine.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("name", ["CUDA_VISIBLE_DEVICES", "MANTLE_TOKEN", "PATH", "a b", ""])
def test_a_machine_cannot_change_the_card_or_the_run(name: str) -> None:
    with pytest.raises(_machine.MachineError):
        _machine.save(None, {name: "1"})


def test_missing_needs_are_named_without_values(tmp_path: Path) -> None:
    (tmp_path / "mantle.json").write_text(
        '{"needs": {"D": "dir", "F": "file", "V": "value", "OK": "dir"}}'
    )
    env = {"D": "/secret/place", "OK": str(tmp_path)}
    lacks = _machine.missing(tmp_path, env)
    assert lacks == ["D（目录不存在）", "F（没设置）", "V（没设置）"]
    (tmp_path / "mantle.json").write_text('{"needs": {"D": "folder"}}')
    with pytest.raises(_machine.MachineError, match="needs"):
        _machine.manifest(tmp_path)
    (tmp_path / "mantle.json").write_text("{")
    with pytest.raises(_machine.MachineError, match="JSON"):
        _machine.manifest(tmp_path)


def test_clone_needs_the_hub_and_a_plain_name() -> None:
    with pytest.raises(_machine.MachineError, match="代码中心"):
        _machine.clone("demo")
    for bad in ("../x", "a..b", "-x", "A"):
        with pytest.raises(_machine.MachineError, match="仓库名"):
            _machine.clone(bad)


def test_check_then_join_registers_once(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    known: list[dict[str, str]] = []

    def send(method: str, path: str, body: dict[str, str] | None) -> tuple[int, object]:
        if method == "POST":
            assert body is not None
            known.append(body)
            return 201, body
        return 200, known

    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope="lab", transport=send))
    join = ["machine", "join", "demo", "--device", DEVICE]
    assert _cli.main(join) == 1  # DATA_DIR is not set: the device is not registered
    assert "DATA_DIR" in capsys.readouterr().err and known == []
    data = home / "set"
    data.mkdir()
    assert _cli.main(["machine", "set", "--repo", "demo", f"DATA_DIR={data}"]) == 0
    assert _cli.main(join) == 0 and _cli.main(join) == 0
    assert (data / "seen").exists()
    assert known == [{"scope": "lab", "name": "demo", "device_id": DEVICE, "path": str(repo)}]
    assert not list((repo / ".mantle" / "runs").iterdir())


@pytest.mark.parametrize("ready", [True, False])
def test_worker_gives_a_run_its_machine_settings(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, ready: bool
) -> None:
    if ready:
        (home / "set").mkdir()
        _machine.save("demo", {"DATA_DIR": str(home / "set"), "HP": "machine"})
    calls = []

    def call(method: str, path: str, body: object = None) -> dict[str, object]:
        calls.append((path.rsplit("/", 1)[-1], body))
        return {}

    client = Mock(call=call, _scope=lambda scope: scope)
    worker = _worker.Worker(client, DEVICE, scope="lab")
    monkeypatch.setattr(worker, "open_run", lambda item, claim: None)
    seen = Mock(return_value=0)
    monkeypatch.setattr(_worker, "supervise", seen)
    claim = {
        "item": {
            "id": "0190abcd-0000-7000-8000-000000000002",
            "scope_id": "lab",
            "device_id": DEVICE,
            "state": "dispatching",
            "command": "python train.py",
            "workdir": "sub",
            "variant_id": "0190abcd-0000-7000-8000-000000000003",
        },
        "env": {
            "MANTLE_CODE_REPO": "demo",
            "MANTLE_CODE_COMMIT": _git(repo, "rev-parse", "HEAD"),
            "HP": "item",
            "CUDA_VISIBLE_DEVICES": "1",
        },
    }
    if not ready:
        with pytest.raises(ValueError, match="checkout failed"):
            worker._launch(claim)
        assert calls[0][0] == "failed" and "DATA_DIR" in str(calls[0][1])
        return
    worker._launch(claim).join(10)
    env, cwd = seen.call_args.kwargs["env"], seen.call_args.kwargs["cwd"]
    assert env["DATA_DIR"] == str(home / "set") and cwd.endswith(
        "runs/0190abcd-0000-7000-8000-000000000002/sub"
    )
    assert (env["HP"], env["CUDA_VISIBLE_DEVICES"]) == ("item", "1")  # the item's own values win


def test_run_replaces_itself_in_a_clean_folder(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(home)
    monkeypatch.setenv("MANTLE_QUEUE_ITEM", "0190ffff-0000")
    start = Mock(side_effect=FileNotFoundError)
    monkeypatch.setattr(os, "execvpe", start)
    commit = _git(repo, "rev-parse", "HEAD")
    run = ["machine", "run", "demo", "--workdir", "sub", "--commit"]
    assert _cli.main([*run, commit, "--", "python", "--lr", "1"]) == 1
    assert "DATA_DIR" in capsys.readouterr().err and not start.called
    _machine.save("demo", {"DATA_DIR": str(home)})
    assert _cli.main([*run, commit, "--", "python", "--lr", "1"]) == 1
    name, argv, env = start.call_args.args
    assert (name, argv) == ("python", ["python", "--lr", "1"])
    assert env["DATA_DIR"] == str(home) and env["MANTLE_QUEUE_ITEM"] == "0190ffff-0000"
    assert Path.cwd() == repo / ".mantle" / "runs" / "0190ffff-0000" / "sub"
    assert _cli.main([*run, "main", "--", "python"]) == 1
