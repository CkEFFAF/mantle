"""Administrator rights on this device: what the client's own account has, and who may use them.

The owner decides on the server which bot may use them here. What was not allowed runs with
``no_new_privs``, so ``sudo`` inside it fails instead of quietly working.
"""

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from typing import Literal

from .quiet import NO_WINDOW

type Held = Literal["root", "sudo", "none", "unsupported"]

_RECHECK_S = 300
_HOLD = (
    "import ctypes,os,sys\n"
    "if ctypes.CDLL(None,use_errno=True).prctl(38,1,0,0,0): sys.exit(126)\n"
    "os.execvp(sys.argv[1],sys.argv[1:])"
)
_seen: tuple[float, Held] | None = None


def held(*, fresh: bool = False) -> Held:
    """``root``: the client itself is root. ``sudo``: it may become root without a password."""
    global _seen
    if not sys.platform.startswith("linux"):
        return "unsupported"
    if os.geteuid() == 0:
        return "root"
    now = time.monotonic()
    if not fresh and _seen is not None and now - _seen[0] < _RECHECK_S:
        return _seen[1]
    found: Held = "none"
    if sudo := shutil.which("sudo"):
        try:
            asked = subprocess.run(
                [sudo, "-n", "true"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                timeout=5,
                check=False,
                creationflags=NO_WINDOW,
            )
            found = "sudo" if asked.returncode == 0 else "none"
        except (OSError, subprocess.TimeoutExpired):
            pass
    _seen = now, found
    return found


def without(argv: Sequence[str]) -> list[str]:
    """The same command, unable to gain rights. Left alone where there are none to gain."""
    if held() != "sudo":
        return list(argv)
    if setpriv := shutil.which("setpriv"):
        return [setpriv, "--no-new-privs", "--", *argv]
    return [sys.executable, "-I", "-S", "-c", _HOLD, *argv]


def as_root(argv: Sequence[str]) -> list[str]:
    if os.geteuid() == 0:
        return list(argv)
    return [shutil.which("sudo") or "sudo", "-n", "-H", "--", *argv]


def kill_session(session: int) -> None:
    """Stop what ``as_root`` started: this account may not signal root's processes itself."""
    script = 'pkill -KILL -s "$1"; kill -KILL -- "-$1"'
    subprocess.run(
        as_root(["/bin/sh", "-c", script, "sh", str(session)]),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        timeout=10,
        check=False,
        creationflags=NO_WINDOW,
    )
