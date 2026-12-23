"""Client releases: signature, unpacking, trial runs, going back and changing over when idle."""

import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import mantle_device
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mantle_device import VERSION, launcher, update
from mantle_device.connection import _ConnectionOperations
from mantle_device.errors import OperationError
from mantle_device.features import CLIENT_UPDATE, FEATURES
from mantle_device.launcher import State

KEY = Ed25519PrivateKey.generate()
KEYS = (base64.b64encode(KEY.public_key().public_bytes_raw()).decode(),)
SOURCE = Path(mantle_device.__file__).parent
NEW = "9.0.0"


def wheel(version: str = NEW, *, broken: bool = False) -> bytes:
    """This client under another version number."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as packed:
        for path in SOURCE.rglob("*.*"):
            if path == SOURCE / "__init__.py" or path.suffix == ".pyc":
                continue
            packed.write(path, "mantle_device/" + path.relative_to(SOURCE).as_posix())
        code = "raise SystemExit(3)" if broken else f"VERSION = {version!r}\n"
        packed.writestr("mantle_device/__init__.py", code)
    return out.getvalue()


def release(data: bytes, version: str = NEW, key: Ed25519PrivateKey = KEY, **about: object):
    manifest = {"version": version, "python": [3, 12], "requires": []}
    manifest |= {"sha256": [hashlib.sha256(data).hexdigest()], **about}
    raw = json.dumps(manifest).encode()
    signed = {"manifest": raw, "signature": key.sign(raw)}
    return {"version": version, "wheels": [base64.b64encode(data).decode()]} | {
        k: base64.b64encode(v).decode() for k, v in signed.items()
    }


def client(folder: Path) -> update.ClientUpdate:
    return update.ClientUpdate(folder, KEYS)


async def test_a_signed_release_is_unpacked_beside_the_running_client(tmp_path: Path) -> None:
    mine = client(tmp_path)
    assert CLIENT_UPDATE in FEATURES
    assert (await mine.run("client.status", {}))["auto"] is True
    seen = await mine.run("client.update", release(wheel()))
    assert (seen["version"], seen["waiting"]) == (VERSION, NEW)
    state = State(tmp_path)
    assert state.chosen(VERSION) == (NEW, str(tmp_path / "client" / NEW))
    assert state.read()["trial"] == NEW and mine.replaced()
    # A newer client installed by hand comes first again.
    assert state.chosen("9.1") == ("9.1", "")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"key": Ed25519PrivateKey.generate()}, "forbidden"),
        ({"sha256": ["0" * 64]}, "forbidden"),
        ({"version": VERSION}, "state_conflict"),
        ({"version": "../9"}, "forbidden"),
        ({"requires": [["no-such-package", [1], None, None]]}, "state_conflict"),
        ({"requires": [["cryptography", [999], None, None]]}, "state_conflict"),
        ({"python": [99, 0]}, "state_conflict"),
    ],
)
async def test_what_a_device_refuses(tmp_path: Path, change: dict, code: str) -> None:
    mine = client(tmp_path)
    with pytest.raises(OperationError) as refused:
        await mine.run("client.update", release(b"x", **change))
    assert refused.value.code == code
    assert not mine.ready.is_set() and State(tmp_path).chosen(VERSION) == (VERSION, "")


async def test_a_release_that_does_not_start_is_never_chosen(tmp_path: Path) -> None:
    mine = client(tmp_path)
    with pytest.raises(OperationError):
        await mine.run("client.update", release(wheel(broken=True)))
    assert mine.status()["failed"]["reason"] == "crashed"
    # Left alone it waits before trying again; the owner can insist.
    with pytest.raises(OperationError, match="paused"):
        await mine.run("client.update", release(wheel()))
    assert (await mine.run("client.update", release(wheel()) | {"asked": True}))["waiting"] == NEW


async def test_the_owner_can_turn_automatic_updates_off(tmp_path: Path) -> None:
    mine = client(tmp_path)
    assert (await mine.run("client.status", {"auto": False}))["auto"] is False
    with pytest.raises(OperationError, match="paused"):
        await mine.run("client.update", release(wheel()))


async def test_the_change_waits_until_nothing_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(update, "QUIET_S", 0.5)
    mine, running = client(tmp_path), [1]
    waiting = asyncio.create_task(mine.changeover(lambda: bool(running)))
    mine.ready.set()
    await asyncio.sleep(1.2)
    assert not waiting.done()
    running.clear()
    with pytest.raises(update.RestartNeeded):
        await asyncio.wait_for(waiting, 5)


async def test_a_client_that_connected_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = State(tmp_path)
    for old in ("8.0.0", NEW):
        (state.folder(old) / "mantle_device").mkdir(parents=True)
    state.write(active=NEW, trial=NEW, previous="8.0.0", failed={"version": NEW})
    monkeypatch.setattr(update, "VERSION", NEW)
    mine = client(tmp_path)
    assert mine.on_trial()
    mine.connected()
    assert state.read() == {"active": NEW}
    assert not state.folder("8.0.0").exists() and state.folder(NEW).exists()


async def test_the_connection_serves_client_operations(tmp_path: Path) -> None:
    operations = _ConnectionOperations(tmp_path, None, client(tmp_path))
    seen = await operations.run("client.status", {}, None, None)  # type: ignore[arg-type]
    assert seen["version"] == VERSION
    assert operations._operations is None


def stub(state: State, version: str, body: str) -> None:
    """A client whose command is ``body``; the launcher in it is the real one."""
    package = state.folder(version) / "mantle_device"
    package.mkdir(parents=True)
    shutil.copy(SOURCE / "launcher.py", package)
    shutil.copy(SOURCE / "quiet.py", package)
    (package / "__init__.py").write_text(f"VERSION = {version!r}\n")
    (package / "cli.py").write_text("import os, sys, time, json\ndef main(argv):\n    " + body)


def start(folder: Path, *words: str) -> "subprocess.Popen[bytes]":
    code = "import sys; from mantle_device.launcher import main; sys.exit(main())"
    command = [sys.executable, "-c", code, "--config-dir", str(folder), "device", *words]
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


@pytest.mark.parametrize(("exit_code", "reason"), [(3, "crashed"), (76, "not_connected")])
def test_a_client_that_never_connected_is_replaced(
    tmp_path: Path, exit_code: int, reason: str
) -> None:
    state = State(tmp_path)
    stub(state, "8.0.0", "print('old again'); return 5")
    stub(state, NEW, f"return {exit_code}")
    state.write(active=NEW, trial=NEW, previous="8.0.0")
    process = start(tmp_path, "run")
    out, _ = process.communicate(timeout=20)
    # The one before it runs again, and its own exit code is passed on.
    assert (process.returncode, out.split()) == (5, [b"old", b"again"])
    failed = state.read()["failed"]
    assert (failed["version"], failed["reason"], failed["count"]) == (NEW, reason, 1)


def test_an_update_starts_the_next_client_and_other_commands_use_it(tmp_path: Path) -> None:
    state = State(tmp_path)
    then = {"active": NEW, "trial": NEW, "previous": "8.0.0"}
    stub(state, "8.0.0", f"open({str(state.path)!r}, 'w').write(json.dumps({then!r})); return 75")
    stub(state, NEW, "print(argv[-1], sys.stdin.read() == ''); return 0")
    state.write(active="8.0.0")
    process = start(tmp_path, "run")
    assert process.communicate(timeout=20)[0].split() == [b"run", b"True"]
    assert start(tmp_path, "status").communicate(timeout=20)[0].split()[0] == b"status"


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGKILL"])  # Windows has no SIGKILL to import.
def test_the_client_ends_with_its_parent(tmp_path: Path, name: str) -> None:
    how = getattr(signal, name)
    state, note = State(tmp_path), tmp_path / "pid"
    stub(state, NEW, f"open({str(note)!r}, 'w').write(str(os.getpid())); time.sleep(60)")
    state.write(active=NEW)
    process = start(tmp_path, "run")
    until = time.monotonic() + 15
    while (not note.exists() or not note.read_text()) and time.monotonic() < until:
        time.sleep(0.05)
    child = int(note.read_text())
    process.send_signal(how)
    process.communicate(timeout=20)
    while time.monotonic() < until:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    os.kill(child, signal.SIGKILL)
    pytest.fail("The client outlived its parent")


def test_versions_and_the_configuration_folder() -> None:
    assert launcher.parts("0.10") > launcher.parts("0.9.9") and launcher.parts("1.0") == (1,)
    assert launcher.parts("1.0rc1") == () == launcher.parts(None)
    assert launcher.config_directory(["--config-dir=/a", "device", "run"]) == Path("/a")
    assert launcher.config_directory(["--config-dir", "/b", "device"]) == Path("/b")


def test_the_published_requirements_are_met_here() -> None:
    sys.path.insert(0, str(SOURCE.parents[1]))
    try:
        import release as builder
    finally:
        sys.path.pop(0)
    wanted = builder.needs(builder.ROOT, builder.PROTOCOL)
    assert ["msgpack", [1, 1], [2], None] in wanted
    assert update.missing({"python": [3, 12], "requires": wanted}) is None
