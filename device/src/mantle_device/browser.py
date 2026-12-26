"""Take a picture of a checked page with the browser that is already on this device.

Only for pages this client made itself. The page gets no scripts, no network and a throw-away
profile, so nothing of the owner's own browser is opened or read.
"""

import os
import signal
import subprocess
import sys
import tempfile
from functools import cache
from pathlib import Path

from .quiet import NO_WINDOW

_NAMES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
    "microsoft-edge-stable",
    "chrome",
)
_MAC = (
    "Google Chrome.app/Contents/MacOS/Google Chrome",
    "Chromium.app/Contents/MacOS/Chromium",
    "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)
_WINDOWS = (
    ("Google", "Chrome", "Application", "chrome.exe"),
    ("Microsoft", "Edge", "Application", "msedge.exe"),
)
_PNG = b"\x89PNG\r\n\x1a\n"
MAX_PNG = 3 * 1024 * 1024
TIMEOUT_S = 15
_PAGE = (
    '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
    '<body style="margin:0;background:#fff">'
)


def _candidates() -> list[Path]:
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        return [Path(root, *parts) for parts in _WINDOWS for root in roots if root]
    found = [Path(folder) / name for name in _NAMES for folder in os.get_exec_path()]
    if sys.platform == "darwin":
        found = [Path("/Applications") / name for name in _MAC] + found
    return found


def find() -> Path | None:
    """A browser installed on the device, never one lying in the project an agent works in."""
    cwd = Path.cwd().resolve()
    for path in _candidates():
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            continue
        if cwd != Path(cwd.anchor) and (
            path.is_relative_to(cwd) or path.resolve().is_relative_to(cwd)
        ):
            continue
        # Not resolved: some of these are wrappers that look at the name they were called by.
        return path
    return None


def _environment(home: str) -> dict[str, str]:
    """No tokens, proxies or settings of the owner reach the browser."""
    if sys.platform == "win32":
        keep = {k: os.environ[k] for k in ("SystemRoot", "SystemDrive") if k in os.environ}
        return {**keep, "TEMP": home, "TMP": home, "USERPROFILE": home}
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": home, "TMPDIR": home}


def picture(browser: Path, svg: str, width: int, height: int) -> bytes:
    """``svg`` as a PNG. The caller has checked that it only holds passive shapes."""
    with tempfile.TemporaryDirectory(prefix="mantle-look-", ignore_cleanup_errors=True) as folder:
        page, out = Path(folder, "page.html"), Path(folder, "page.png")
        page.write_text(_PAGE + svg, encoding="utf8")
        command = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-dev-shm-usage",
            "--host-resolver-rules=MAP * ~NOTFOUND",
            f"--user-data-dir={Path(folder, 'profile')}",
            f"--window-size={width},{height}",
            f"--screenshot={out}",
        ]
        if sys.platform != "win32" and os.geteuid() == 0:
            command.append("--no-sandbox")  # Chrome does not start for root otherwise.
        process = subprocess.Popen(
            [*command, page.as_uri()],
            cwd=folder,
            env=_environment(folder),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
            start_new_session=sys.platform != "win32",
        )
        try:
            process.wait(TIMEOUT_S)
        finally:
            _stop(process)
        data = out.read_bytes() if out.stat().st_size <= MAX_PNG else b""
    if not data.startswith(_PNG):
        raise ValueError
    return data


def _stop(process: subprocess.Popen[bytes]) -> None:
    """The browser starts helpers. None of them stays behind."""
    try:
        if sys.platform != "win32":
            os.killpg(process.pid, signal.SIGKILL)
        elif process.poll() is None:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
                check=False,
                timeout=5,
            )
    except (OSError, subprocess.SubprocessError):
        pass
    if process.poll() is None:
        process.kill()
    process.wait(5)


@cache
def usable() -> Path | None:
    """The browser, if it really gives a picture here. Some are installed and cannot."""
    browser = find()
    if browser is None:
        return None
    try:
        picture(browser, '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"/>', 40, 40)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return browser
