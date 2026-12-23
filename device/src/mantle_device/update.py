"""Take a signed client release from the server and unpack it next to the running one (m15 §4).

The release travels over the connection the device already has. That is the shortest way there is
for a file this small, and the only one that works for a device behind a jump host or without
access to a package index. Nothing is installed with pip: a release is pure Python and only its
own packages change. One that needs a newer third-party package says so instead of guessing.
"""

import asyncio
import base64
import hashlib
import importlib.metadata
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import VERSION
from .errors import DeviceError, OperationError
from .launcher import State, parts
from .quiet import NO_WINDOW

# Releases are signed off the server; the matching key never leaves the release machine.
KEYS = ("JhRQc659KzX54gBjoHcmtQAg/eL2oMtApKGwe9jynfY=",)
MAX_BYTES = 700_000
QUIET_S = 3.0
TRIAL_S = 120.0
RETRY_S = 3600
ATTEMPTS = 3
_CHECK = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "import mantle_device.cli, mantle_device.connection, mantle_device.operations; "
    "import mantle_device; print(mantle_device.VERSION)"
)


class RestartNeeded(DeviceError):
    """A newer client is ready and nothing is running."""


class NotConnected(DeviceError):
    """A new client could not connect in time."""


def _refuse(message: str, code: str = "validation_failed") -> OperationError:
    return OperationError(code, message)


def verified(args: dict[str, Any], keys: tuple[str, ...]) -> tuple[dict[str, Any], list[bytes]]:
    """The signed description of a release and its wheels, or a refusal."""
    try:
        manifest = base64.b64decode(args["manifest"], validate=True)
        signature = base64.b64decode(args["signature"], validate=True)
        wheels = [base64.b64decode(item, validate=True) for item in args["wheels"]]
    except (KeyError, TypeError, ValueError):
        raise _refuse("Invalid client release") from None
    if len(manifest) > 16_384 or not wheels or sum(map(len, wheels)) > MAX_BYTES:
        raise _refuse("Invalid client release")
    for key in keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(signature, manifest)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise _refuse("The client release is not signed by Mantle", "forbidden")
    about = json.loads(manifest)
    if not parts(about["version"]) or about["sha256"] != [
        hashlib.sha256(wheel).hexdigest() for wheel in wheels
    ]:
        raise _refuse("The client release does not match its signature", "forbidden")
    return about, wheels


def missing(about: dict[str, Any]) -> str | None:
    """What this Python environment lacks for a release, in words, or ``None``."""
    if sys.version_info[:2] < tuple(about["python"]):
        return "Python " + ".".join(map(str, about["python"]))
    for name, low, high, system in about["requires"]:
        if system and system != sys.platform:
            continue
        try:
            found = importlib.metadata.version(name).split("+")[0]
        except importlib.metadata.PackageNotFoundError:
            return name
        numbers = tuple(int(n) for n in found.split(".") if n.isdigit())
        if numbers < tuple(low) or (high and numbers >= tuple(high)):
            return f"{name} {'.'.join(map(str, low))}"
    return None


def _check(folder: Path) -> str:
    done = subprocess.run(
        [sys.executable, "-P", "-c", _CHECK, str(folder)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=60,
        check=False,
        creationflags=NO_WINDOW,
    )
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""


def install(state: State, args: dict[str, Any], keys: tuple[str, ...]) -> str:
    """Unpack a verified release and make it the next client to start. Returns its version."""
    about, wheels = verified(args, keys)
    version = str(about["version"])
    if parts(version) <= parts(VERSION):
        raise _refuse("This client is already up to date", "state_conflict")
    if lacks := missing(about):
        held = {**state.failure(version, "needs"), "needs": lacks, "count": ATTEMPTS}
        state.write(failed=held)
        raise _refuse(f"The new client needs {lacks}", "state_conflict")
    state.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=state.home, prefix=".new-") as staging:
        folder = Path(staging) / "files"
        for wheel in wheels:
            with zipfile.ZipFile(io.BytesIO(wheel)) as packed:
                packed.extractall(folder)
        if _check(folder) != version:
            state.write(failed=state.failure(version, "crashed"))
            raise _refuse("The new client does not start on this device", "internal_error")
        target = state.folder(version)
        shutil.rmtree(target, ignore_errors=True)
        folder.rename(target)
    now, running = state.read(), state.chosen(VERSION)
    state.write(
        active=version,
        trial=version,
        previous=now.get("active") if running[1] and running[0] != version else None,
    )
    return version


class ClientUpdate:
    """Updates of one running client: what is ready, and when it is safe to change over."""

    def __init__(self, directory: Path, keys: tuple[str, ...] = KEYS) -> None:
        self.state = State(directory)
        self._keys = keys
        self._working = asyncio.Lock()
        self.ready = asyncio.Event()

    def _held(self, failed: object, target: str) -> bool:
        """A release that did not work is tried again later, a few times."""
        if not isinstance(failed, dict) or failed.get("version") != target:
            return False
        return (
            failed.get("count", 0) >= ATTEMPTS or time.time() < float(failed.get("at", 0)) + RETRY_S
        )

    def status(self) -> dict[str, Any]:
        now = self.state.read()
        return {
            "version": VERSION,
            "auto": now.get("auto") is not False,
            "waiting": now.get("active") if self.ready.is_set() else None,
            "failed": now.get("failed"),
        }

    async def run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if op == "client.status":
            if isinstance(args.get("auto"), bool):
                await asyncio.to_thread(self.state.write, auto=args["auto"])
            return self.status()
        if op != "client.update":
            raise OperationError("not_found", f"This device does not offer {op}")
        async with self._working:
            now = self.state.read()
            if not self.ready.is_set():
                if args.get("asked") is not True and (
                    now.get("auto") is False
                    or self._held(now.get("failed"), str(args.get("version")))
                ):
                    raise _refuse("Automatic updates are paused on this device", "state_conflict")
                await asyncio.to_thread(install, self.state, args, self._keys)
                self.ready.set()
        return self.status()

    async def changeover(self, busy: Callable[[], bool]) -> None:
        """Wait until an update is ready and nothing has run for a moment, then ask to restart."""
        await self.ready.wait()
        quiet = 0.0
        while quiet < QUIET_S:
            await asyncio.sleep(0.5)
            quiet = 0.0 if busy() else quiet + 0.5
        raise RestartNeeded("A newer client is ready")

    def on_trial(self) -> bool:
        return self.state.read().get("trial") == VERSION

    def connected(self) -> None:
        """This client works: keep it, and drop the ones it replaced."""
        now = self.state.read()
        if now.get("trial") != VERSION:
            return
        self.state.write(trial=None, failed=None, previous=None)
        for old in self.state.home.iterdir():
            if old.is_dir() and old.name != VERSION:
                shutil.rmtree(old, ignore_errors=True)

    def replaced(self) -> bool:
        """Another client on this device was updated while this one waited for its turn."""
        active = self.state.read().get("active")
        return parts(active) > parts(VERSION) and self.state.chosen(VERSION)[0] != VERSION
