"""Machine settings and repositories of the code hub (m32 §4.18.1)."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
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


@pytest.fixture
def device_python(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """What a queue worker gives a command: MANTLE_PYTHON, with the client's ``mantle`` beside it."""
    tools = home / "bin"
    tools.mkdir()
    sdk_folder = Path(_machine.__file__).parents[1]
    (tools / "mantle").write_text(
        f'#!/bin/sh\nshift 2\nPYTHONPATH={sdk_folder} exec {sys.executable} -m mantle_sdk "$@"\n'
    )
    (tools / "mantle").chmod(0o755)
    monkeypatch.setenv("MANTLE_PYTHON", str(tools / "python"))
    monkeypatch.setenv("MANTLE_QUEUE_ITEM", "0190ffff-0000")
    return tools


def test_submit_runs_a_pushed_commit_with_the_settings_of_the_device(
    home: Path,
    repo: Path,
    device_python: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    send = Mock(side_effect=lambda method, path, body: (200, {"variant_id": "v", "id": "i"}))
    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope="lab", transport=send))
    monkeypatch.chdir(repo)
    code = "import os,sys,time; print(os.getpid(), os.getcwd(), sys.argv[1:], flush=True)"
    code += "; print(os.environ['DATA_DIR'], flush=True); time.sleep(60)"
    train = ["python", "-c", code, "a b", "$HOME"]
    submit = ["queue", "submit", "idea/v", "--repo", "demo", "--workdir", "sub", "--cmd"]
    assert _cli.main([*submit, _worker.shlex.join(train)]) == 0
    body = send.call_args.args[2]
    assert body["code"] == {"repo": "demo", "commit": _git(repo, "rev-parse", "HEAD")}
    command = _worker.shlex.split(body["command"])

    refused = subprocess.run(command, capture_output=True, text=True, check=False)
    assert refused.returncode == 1 and "DATA_DIR" in refused.stderr

    _machine.save("demo", {"DATA_DIR": str(home / "it's here")}, [str(Path(sys.executable).parent)])
    (home / "it's here").mkdir()
    child = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    assert child.stdout is not None
    where = repo / ".mantle" / "runs" / "0190ffff-0000" / "sub"
    # The training has the place of the command itself, so the queue's stop reaches it.
    assert child.stdout.readline().strip() == f"{child.pid} {where} ['a b', '$HOME']"
    assert child.stdout.readline().strip() == str(home / "it's here")
    child.terminate()
    assert child.wait(10) == -15

    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "not pushed")
    sent = send.call_count
    assert _cli.main([*submit, "python x.py"]) == 1
    assert "git push" in capsys.readouterr().err and send.call_count == sent


def test_other_repositories_are_submitted_as_before(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(home)
    assert _cli._managed("python x.py", "other", "a" * 40, ".") == "python x.py"


def test_settings_keep_the_experiment_sdk_and_write_out_no_token(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MANTLE_TOKEN", "secret-token")
    monkeypatch.setenv("PYTHONPATH", "/sdk")
    _machine.save("demo", {"DATA_DIR": str(home), "PYTHONPATH": "/own"})
    text = _machine.script("demo", _git(repo, "rev-parse", "HEAD"), ".", ["python"])
    assert "export PYTHONPATH=/own:/sdk\n" in text and "secret-token" not in text


def test_a_working_copy_is_apart_from_the_one_for_runs(home: Path, repo: Path) -> None:
    (home / "full").mkdir()
    (home / "full" / "x").touch()
    with pytest.raises(_machine.MachineError, match="不是空的"):
        _machine.work_copy("demo", str(home / "full"))
    with pytest.raises(_machine.MachineError, match="代码中心"):
        _machine.work_copy("demo", str(home / "new"))


class _Server(BaseHTTPRequestHandler):
    got: list[tuple[str, str, dict[str, Any]]]

    def _take(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.got.append((self.command, self.path, body))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_POST = do_PATCH = _take  # noqa: N815

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[tuple[str, list[tuple[str, str, dict[str, Any]]]]]:
    got: list[tuple[str, str, dict[str, Any]]] = []
    http = HTTPServer(("127.0.0.1", 0), type("Handler", (_Server,), {"got": got}))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}", got
    http.shutdown()
    http.server_close()


_TRAIN = """
import os, pathlib, sys, time
print(os.getpid(), flush=True)
print("Training epoch: 7", flush=True)
sys.stdout.buffer.write(b"\\xff\\n")
print("to stderr", file=sys.stderr)
pathlib.Path("out").mkdir()
pathlib.Path("out/val_ep7.json").write_text('{"acc": 0.5}')
time.sleep(1)  # Epochs are told by a thread of their own.
sys.exit(3)
"""


def _run_under_an_old_worker(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, url: str, code: str = _TRAIN
) -> "subprocess.Popen[bytes]":
    (repo / ".mantle").mkdir(exist_ok=True)
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    rules = '[[files]]\nglob = "out/val_ep{step}.json"\nprefix = "val/"\n'
    (repo / ".mantle" / "capture.toml").write_text(rules)
    _git(repo, "add", "-f", ".mantle/capture.toml")
    _git(repo, "commit", "-q", "-m", "rules")
    _machine.save("demo", {"DATA_DIR": str(home)})
    monkeypatch.setenv("MANTLE_URL", url)
    monkeypatch.setenv("MANTLE_TOKEN", "t")
    monkeypatch.setenv("MANTLE_QUEUE_ITEM", "0190ffff-0001")
    monkeypatch.setenv("MANTLE_RUN_ID", DEVICE)
    monkeypatch.setenv("MANTLE_CODE_PATH", str(repo))
    monkeypatch.chdir(home)
    text = _machine.script(
        "demo", _git(repo, "rev-parse", "HEAD"), ".", [sys.executable, "-c", code]
    )
    return subprocess.Popen(["bash", "-c", text], stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_a_run_under_an_old_worker_still_reports_epochs_and_metrics(
    home: Path,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: tuple[str, list[tuple[str, str, dict[str, Any]]]],
) -> None:
    url, got = server
    child = _run_under_an_old_worker(home, repo, monkeypatch, url)
    out, err = child.communicate(timeout=30)
    # Same process, same exit code, output untouched; everything is sent before the pipes close.
    assert child.returncode == 3
    assert out == f"{child.pid}\nTraining epoch: 7\n".encode() + b"\xff\n" and err == b"to stderr\n"
    progress = {"done": 7, "total": None, "unit": "epoch"}
    assert ("PATCH", f"/v1/experiments/{DEVICE}", {"summary": {"_log_progress": progress}}) in got
    points = [body["points"] for _, path, body in got if path.endswith("/metrics")]
    assert points == [[{"key": "val/acc", "step": 7, "value": 0.5}]]


def test_a_failing_reader_does_not_hurt_the_training(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code = "print('x' * 300000); print('end')"
    real, script = sys.executable, _machine.script
    monkeypatch.setattr(sys, "executable", "/no/such/python")
    monkeypatch.setattr(_machine, "script", lambda r, c, w, cmd: script(r, c, w, [real, *cmd[1:]]))
    child = _run_under_an_old_worker(home, repo, monkeypatch, "http://127.0.0.1:9", code)
    out, _ = child.communicate(timeout=30)
    assert child.returncode == 0 and out.endswith(b"x\nend\n") and len(out) == 300005


def test_a_worker_that_watches_the_folder_itself_is_left_to_it(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _machine.save("demo", {"DATA_DIR": str(home)})
    monkeypatch.setenv("MANTLE_QUEUE_ITEM", "0190ffff-0002")
    monkeypatch.setenv("MANTLE_RUN_ID", DEVICE)
    commit = _git(repo, "rev-parse", "HEAD")
    assert "machine attend" in _machine.script("demo", commit, ".", ["python"])
    monkeypatch.chdir(repo / ".mantle" / "runs" / "0190ffff-0002")
    assert "machine attend" not in _machine.script("demo", commit, ".", ["python"])
