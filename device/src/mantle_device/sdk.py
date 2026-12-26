"""The experiment SDK that ships with the client, and the access its owner gave it (m32 §4.18).

Agents started here, and ``mantle device sdk``, find the package without anything being installed.
The access is one personal token the owner sends by pressing a button on the device page. It is
kept like the device key, never printed, and stays out of duty runs.
"""

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .errors import DeviceError, OperationError
from .quiet import NO_WINDOW
from .storage import Configuration, _dpapi, _read, atomic_write, prepare_directory

FEATURE = "client.sdk.v1"
_FILE = "sdk.key"
_PROBE_S = 25
# Runs the shipped package the way an agent does: the exit code says how far it got.
_PROBE = """
import os, sys
from mantle_sdk._run import http_transport
try:
    send = http_transport(os.environ["MANTLE_URL"], os.environ["MANTLE_TOKEN"], 12.0)
    status, _ = send("GET", "/v1/experiment-projects", None)
except (OSError, ValueError):
    sys.exit(3)
sys.exit(0 if status == 200 else 4 if status in (401, 403) else 3)
"""


def package() -> Path | None:
    """The folder to put on the import path."""
    here = Path(__file__).resolve()
    shipped = here.with_name("_sdk")
    if (shipped / "mantle_sdk").is_dir():
        return shipped
    # Development checkout only.
    device = here.parents[2]
    source = device.parent / "packages/mantle-sdk/src"
    if device.name == "device" and (source / "mantle_sdk").is_dir():
        return source
    return None


def _python() -> str:
    """The interpreter that can print: the background client may itself run without a console."""
    here = Path(sys.executable)
    talking = here.with_name("python.exe")
    return str(talking if here.name.lower() == "pythonw.exe" and talking.is_file() else here)


def save(directory: Path, token: str) -> None:
    prepare_directory(directory)
    value = token.encode("ascii")
    atomic_write(directory / _FILE, _dpapi(value, protect=True) if os.name == "nt" else value)


def forget(directory: Path) -> None:
    (directory / _FILE).unlink(missing_ok=True)


def _saved(directory: Path) -> str | None:
    try:
        value = _read(directory / _FILE, 4096)
        return (_dpapi(value, protect=False) if os.name == "nt" else value).decode("ascii")
    except (DeviceError, OSError, ValueError):
        return None


def environment(directory: Path) -> dict[str, str]:
    """What a program needs to use the SDK. A token set on the device by hand comes first."""
    found: dict[str, str] = {}
    if (source := package()) is not None:
        rest = os.environ.get("PYTHONPATH")
        found["PYTHONPATH"] = os.pathsep.join([rest, str(source)] if rest else [str(source)])
        found["MANTLE_PYTHON"] = _python()
    if os.environ.get("MANTLE_TOKEN"):
        return found
    if token := _saved(directory):
        try:
            server = Configuration(directory).load().server
        except DeviceError:
            return found
        found |= {"MANTLE_URL": server, "MANTLE_TOKEN": token}
    return found


def _probe(directory: Path) -> str | None:
    """Why the SDK does not work here, or None when the server answered it."""
    if package() is None:
        return "missing"
    try:
        done = subprocess.run(
            [_python(), "-c", _PROBE],
            env={**os.environ, **environment(directory)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_PROBE_S,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unreachable"
    return {0: None, 3: "unreachable", 4: "refused"}.get(done.returncode, "missing")


async def run(directory: Path, args: dict[str, Any]) -> dict[str, object]:
    """``token`` text stores access, ``null`` removes it, and leaving it out only asks."""
    if "token" in args:
        token = args["token"]
        if token is None:
            await asyncio.to_thread(forget, directory)
        elif isinstance(token, str) and token.startswith("mtl_pat_") and token.isascii():
            await asyncio.to_thread(save, directory, token)
        else:
            raise OperationError("validation_failed", "The access token is invalid")
    own = bool(os.environ.get("MANTLE_TOKEN"))
    stored = await asyncio.to_thread(_saved, directory) is not None
    problem = await asyncio.to_thread(_probe, directory) if own or stored else None
    return {"own": own, "stored": stored, "problem": problem}


def install(python: str) -> str:
    """Put the package into another Python, for trainings that clear PYTHONPATH."""
    source = package()
    if source is None:
        raise DeviceError("This client was installed without the experiment SDK")
    ask = (
        "import sys,sysconfig;print(sysconfig.get_path('purelib'));sys.exit(sys.version_info<(3,8))"
    )
    try:
        done = subprocess.run(
            [python, "-I", "-c", ask],
            capture_output=True,
            text=True,
            timeout=_PROBE_S,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise DeviceError(f"{python} does not run") from None
    home = Path(done.stdout.strip() or ".")
    if done.returncode or not home.is_absolute() or not home.is_dir():
        raise DeviceError(f"{python} must be Python 3.8 or later")
    target, fresh = home / "mantle_sdk", home / f".mantle_sdk-{os.getpid()}"
    try:
        shutil.copytree(source / "mantle_sdk", fresh, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.rmtree(target, ignore_errors=True)
        fresh.rename(target)
    except OSError:
        shutil.rmtree(fresh, ignore_errors=True)
        raise DeviceError(f"{home} cannot be written to") from None
    return str(target)


def command(directory: Path, argv: list[str]) -> int:
    """``mantle device sdk ARGS``: the SDK command line with this device's access."""
    if argv[:1] == ["install"]:
        python = argv[2] if len(argv) == 3 and argv[1] == "--python" else ""
        if not python:
            raise DeviceError("Usage: mantle device sdk install --python /path/to/python")
        print(f"Installed in {install(python)}")
        return 0
    if package() is None:
        raise DeviceError("This client was installed without the experiment SDK")
    env = {**os.environ, **environment(directory)}
    if not env.get("MANTLE_TOKEN") and argv[:1] not in (
        [],
        ["guide"],
        ["help"],
        ["--help"],
        ["-h"],
    ):
        raise DeviceError("Turn on the experiment SDK on this device's page in Mantle first")
    done = subprocess.run([_python(), "-m", "mantle_sdk", *argv], env=env, creationflags=NO_WINDOW)
    return done.returncode
