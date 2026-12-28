"""The experiment SDK that comes with the client, and the access the owner gives it."""

import base64
import os
import stat
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from uuid import UUID

import pytest
from mantle_device import sdk
from mantle_device.acp import _agent_environment
from mantle_device.connection import _ConnectionOperations
from mantle_device.errors import DeviceError, OperationError
from mantle_device.features import FEATURES
from mantle_device.storage import Configuration, Enrollment, KeyRef

TOKEN = "mtl_pat_" + "A" * 8 + "_" + "B" * 52


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("MANTLE_URL", "MANTLE_TOKEN", "PYTHONPATH"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def server() -> Iterator[tuple[str, list[str], list[int]]]:
    asked: list[str] = []
    status = [200]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(f"{self.path} {self.headers['Authorization']}")
            self.send_response(status[0])
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *_: object) -> None:
            return None

    http = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{http.server_port}", asked, status
    http.shutdown()
    thread.join()
    http.server_close()


def enrolled(directory: Path, server: str) -> Path:
    Configuration(directory).save(
        Enrollment(
            device_id=UUID(int=1),
            server=server,
            device_endpoint=server,
            certificate_pem="c",
            ca_pem="c",
            key=KeyRef(id="0" * 32, backend="file"),
        )
    )
    return directory


async def ask(directory: Path, args: dict[str, object]) -> object:
    async def quiet(level: str, message: str) -> None:
        return None

    return await _ConnectionOperations(directory, None).run("client.sdk", args, quiet, None)


async def test_access_is_stored_checked_and_taken_back(
    tmp_path: Path, server: tuple[str, list[str], list[int]]
) -> None:
    url, asked, status = server
    home = enrolled(tmp_path / "mantle", url)
    assert sdk.FEATURE in FEATURES
    assert await ask(home, {}) == {"own": False, "stored": False, "problem": None}
    assert "MANTLE_TOKEN" not in sdk.environment(home) and not asked

    given = await ask(home, {"token": TOKEN})
    assert given == {"own": False, "stored": True, "problem": None}
    assert asked == [f"/v1/experiment-projects Bearer {TOKEN}"]
    found = sdk.environment(home)
    assert (found["MANTLE_URL"], found["MANTLE_TOKEN"]) == (url, TOKEN)
    if os.name == "posix":
        assert stat.S_IMODE((home / "sdk.key").stat().st_mode) == 0o600
    else:
        assert TOKEN.encode() not in (home / "sdk.key").read_bytes()

    status[0] = 401
    assert await ask(home, {}) == {"own": False, "stored": True, "problem": "refused"}
    status[0] = 502
    assert await ask(home, {}) == {"own": False, "stored": True, "problem": "unreachable"}
    assert await ask(home, {"token": None}) == {"own": False, "stored": False, "problem": None}
    assert "MANTLE_TOKEN" not in sdk.environment(home)


@pytest.mark.parametrize("token", ["", "secret", 7, "mtl_pat_é"])
async def test_anything_but_an_access_token_is_refused(tmp_path: Path, token: object) -> None:
    home = enrolled(tmp_path / "mantle", "http://127.0.0.1:1")
    sdk.save(home, TOKEN)
    with pytest.raises(OperationError):
        await ask(home, {"token": token})
    assert sdk.environment(home)["MANTLE_TOKEN"] == TOKEN


def test_agents_find_the_sdk_and_duties_do_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = enrolled(tmp_path / "mantle", "https://mantle.example.test")
    sdk.save(home, TOKEN)
    monkeypatch.setenv("PYTHONPATH", "mine")
    env = _agent_environment(False, None, sdk.environment(home))
    assert env["MANTLE_TOKEN"] == TOKEN and env["PYTHONPATH"].startswith("mine" + os.pathsep)
    shown = subprocess.run(
        [env["MANTLE_PYTHON"], "-m", "mantle_sdk", "queue", "--help"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert shown.returncode == 0 and "submit" in shown.stdout, shown.stderr
    duty = _agent_environment(True, None, sdk.environment(home))
    assert not any(k.startswith("MANTLE_") for k in duty) and duty["PYTHONPATH"] == "mine"

    # What the owner set on the device by hand comes first, as a pair.
    monkeypatch.setenv("MANTLE_TOKEN", "by-hand")
    env = _agent_environment(False, None, sdk.environment(home))
    assert env["MANTLE_TOKEN"] == "by-hand" and "MANTLE_URL" not in env


def test_the_command_line_uses_the_access_and_forgetting_removes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mantle_device import cli

    home = enrolled(tmp_path / "mantle", "http://127.0.0.1:1")
    at = ["--config-dir", str(home), "device"]
    with pytest.raises(DeviceError):
        sdk.command(home, ["queue", "--help"])
    assert cli.main([*at, "sdk", "queue", "--help"]) == 1
    sdk.save(home, TOKEN)
    assert cli.main([*at, "sdk", "queue", "--help"]) == 0
    assert cli.main([*at, "forget"]) == 0
    assert not (home / "sdk.key").exists()


def test_the_background_client_names_the_interpreter_that_can_print(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet, talking = tmp_path / "pythonw.exe", tmp_path / "python.exe"
    monkeypatch.setattr(sys, "executable", str(quiet))
    assert sdk._python() == str(quiet)
    talking.touch()
    assert sdk._python() == str(talking)


def test_the_wheel_carries_the_whole_sdk(tmp_path: Path) -> None:
    device = Path(__file__).parents[1]
    subprocess.run(["uv", "build", "--wheel", "-q", "-o", str(tmp_path), str(device)], check=True)
    (wheel,) = tmp_path.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    source = device.parent / "packages/mantle-sdk/src/mantle_sdk"
    wanted = {f"mantle_device/_sdk/mantle_sdk/{p.name}" for p in source.glob("*.py")}
    assert wanted and wanted <= names
    assert len(base64.b64encode(wheel.read_bytes())) < 700_000


def test_a_python_that_clears_its_path_gets_the_package_once_and_for_all(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", tmp_path / "env"], check=True)
    python = tmp_path / ("env/Scripts/python.exe" if os.name == "nt" else "env/bin/python")
    for _ in range(2):  # Again brings the newer one.
        assert sdk.command(tmp_path, ["install", "--python", str(python)]) == 0
    say = "import mantle_sdk; print(mantle_sdk.__file__)"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run([python, "-c", say], env=env, capture_output=True, text=True, check=True)
    assert str(tmp_path / "env") in done.stdout and "Installed in" in capsys.readouterr().out
    for wrong in (["install"], ["install", "--python", str(tmp_path / "none")]):
        with pytest.raises(DeviceError):
            sdk.command(tmp_path, wrong)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    made: list[list[str]] = []

    def call(directory: Path, argv: list[str], *, held: int | None = None) -> int:
        made.append([*argv, "alone" if held is None else "in its place"])
        return 0

    monkeypatch.setattr(sdk, "_call", call)
    monkeypatch.setenv("MANTLE_TOKEN", TOKEN)
    return made


def test_only_one_queue_worker_runs_and_it_is_remembered_on_request(
    tmp_path: Path, calls: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    worker = ["queue", "worker", "--device", "d"]
    with pytest.raises(DeviceError, match="MANTLE_SCOPE"):
        sdk.command(home, [*worker, "--keep"])
    monkeypatch.setenv("MANTLE_SCOPE", "user:u/domain:research/project:p")
    assert sdk.command(home, worker) == 0 and sdk._kept(home) is None
    assert sdk.command(home, [*worker, "--keep"]) == 0
    assert calls == [[*worker, "in its place"]] * 2
    assert sdk._kept(home) == (worker, "user:u/domain:research/project:p")

    with sdk._place(home) as mine:
        assert mine is not None
        assert sdk.command(home, worker) == 0 and len(calls) == 2
        assert sdk.command(home, [*worker, "--once"]) == 0 and calls[-1][-1] == "alone"
    assert sdk.command(home, ["queue", "worker", "--no-keep"]) == 0 and sdk._kept(home) is None


def test_the_client_starts_a_remembered_worker_only_when_none_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, begun = tmp_path / "home", []
    monkeypatch.setattr(sdk.subprocess, "Popen", lambda argv, **more: begun.append((argv, more)))
    monkeypatch.setenv("MANTLE_TOKEN", TOKEN)
    home.mkdir(mode=0o700)
    assert not sdk.revive(home)
    kept = home / sdk._KEPT
    for wrong in (b"{", b'{"argv": ["run", "rm"], "scope": null}', b"[]"):
        sdk.atomic_write(kept, wrong)
        assert not sdk.revive(home)
    sdk.atomic_write(kept, b'{"argv": ["queue", "worker", "--device", "d"], "scope": "s"}')
    with sdk._place(home):
        assert not sdk.revive(home)
    assert sdk.revive(home)
    ((argv, more),) = begun
    assert argv[-6:] == ["device", "sdk", "queue", "worker", "--device", "d"]
    assert more["env"]["MANTLE_SCOPE"] == "s"
    monkeypatch.delenv("MANTLE_TOKEN")
    assert not sdk.revive(home) and len(begun) == 1


@pytest.mark.skipif(os.name == "nt", reason="the place is passed on by descriptor")
def test_the_worker_keeps_its_place_when_its_parent_is_gone(tmp_path: Path) -> None:
    home = tmp_path / "home"
    with sdk._place(home) as mine:
        assert mine is not None
        child = subprocess.Popen(
            [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, pass_fds=(mine,)
        )
    try:
        with sdk._place(home) as other:
            assert other is None
    finally:
        child.communicate(b"\n")
    with sdk._place(home) as other:
        assert other is not None


def test_the_command_that_starts_a_worker_reaches_the_client(tmp_path: Path) -> None:
    root = str(Path(sdk.__file__).resolve().parents[1])
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            sdk._CHILD,
            root,
            "--config-dir",
            str(tmp_path / "h"),
            "device",
            "sdk",
            "guide",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0 and "mantle.init" in done.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console and file handles")
def test_a_hidden_sdk_command_keeps_its_error_log(tmp_path: Path) -> None:
    from mantle_device.quiet import NO_WINDOW

    log = tmp_path / "worker.log"
    with log.open("wb") as output:
        done = subprocess.run(
            [
                sys.executable,
                "-c",
                sdk._CHILD,
                str(Path(sdk.__file__).resolve().parents[1]),
                "--config-dir",
                str(tmp_path / "h"),
                "device",
                "sdk",
                "invalid-sdk-command",
            ],
            env={**os.environ, "MANTLE_TOKEN": TOKEN},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            creationflags=NO_WINDOW,
            timeout=60,
        )
    assert done.returncode == 2 and b"invalid-sdk-command" in log.read_bytes()
