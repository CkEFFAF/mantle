"""Collect bounded, user-previewable device inventory from local operating system sources."""

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Collection
from pathlib import Path

from mantle_protocol import INVENTORY_CATEGORIES
from pydantic import JsonValue

from . import VERSION, admin
from .errors import DeviceError
from .quiet import NO_WINDOW

type JsonObject = dict[str, JsonValue]


def exclusions(raw: str) -> tuple[str, ...]:
    names = tuple(sorted({item.strip() for item in raw.split(",") if item.strip()}))
    if not set(names) <= INVENTORY_CATEGORIES:
        raise DeviceError("Use a supported inventory category in --exclude")
    return names


def _run(command: str, *args: str) -> str:
    executable = shutil.which(command)
    if executable is None:
        return ""
    try:
        result = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            errors="replace",
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout[:16384] if result.returncode == 0 else ""


def _system() -> JsonObject:
    import locale

    return {
        "family": platform.system().casefold(),
        "version": platform.release(),
        "kernel": platform.version(),
        "hostname": platform.node(),
        "architecture": platform.machine(),
        "time_zone": time.tzname[0],
        "locale": locale.getlocale()[0],
        "client_version": VERSION,
        "admin": admin.held(fresh=True),
    }


def _windows_processor_snapshot(libraries: Path) -> tuple[str, int] | None:
    # On Windows, the one-shot model and memory probes load WMI and system
    # memory tooling. Let a short-lived interpreter own that state.
    if sys.platform != "win32" or getattr(sys, "frozen", False):
        return None
    script = (
        "import json,platform,sys; sys.path.append(sys.argv[1]); import psutil; "
        "print(json.dumps([platform.processor() or platform.machine(), psutil.virtual_memory().total]))"
    )
    try:
        probe = subprocess.run(
            [
                getattr(sys, "_base_executable", sys.executable),
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                "-c",
                script,
                str(libraries),
            ],
            capture_output=True,
            encoding="utf-8",
            creationflags=NO_WINDOW,
            timeout=3,
            check=True,
        )
        model, ram = json.loads(probe.stdout)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        # Use the existing probes when the interpreter cannot return a snapshot.
        return None
    if not isinstance(model, str) or type(ram) is not int or ram < 0:
        return None
    return model, ram


def _linux_cpu(info: Path = Path("/proc/cpuinfo")) -> str:
    """The marketing name; ``platform.processor`` only says ``x86_64`` on Linux."""
    try:
        text = info.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for row in text.splitlines():
        name, _, value = row.partition(":")
        if name.strip() == "model name":
            return " ".join(value.split())[:200]
    return ""


def _processor() -> JsonObject:
    import psutil

    libraries = psutil.__file__
    snapshot = _windows_processor_snapshot(Path(libraries).parent.parent) if libraries else None
    model, ram = snapshot or (
        _linux_cpu() or platform.processor() or platform.machine(),
        psutil.virtual_memory().total,
    )
    return {
        "model": model,
        "cores": psutil.cpu_count(logical=False),
        "threads": psutil.cpu_count(),
        "ram_bytes": ram,
    }


def _storage() -> JsonObject:
    import psutil

    mounts: list[JsonValue] = []
    for disk in psutil.disk_partitions()[:32]:
        try:
            usage = psutil.disk_usage(disk.mountpoint)
        except OSError:
            continue
        mounts.append(
            {
                "device": disk.device,
                "mount": disk.mountpoint,
                "filesystem": disk.fstype,
                "size_bytes": usage.total,
                "free_bytes": usage.free,
            }
        )
    return {"mounts": mounts}


def _accelerators() -> JsonObject:
    gpus: list[JsonValue] = []
    nvidia = _run(
        "nvidia-smi",
        "--query-gpu=name,memory.total,driver_version",
        "--format=csv,noheader,nounits",
    )
    if nvidia:
        import csv

        for row in csv.reader(nvidia.splitlines(), skipinitialspace=True):
            if len(row) != 3:
                continue
            model, memory, driver = row
            gpu: JsonObject = {"vendor": "NVIDIA", "model": model[:256], "driver": driver[:64]}
            if memory.isdigit():
                gpu["vram_gb"] = round(int(memory) / 1024, 2)
            gpus.append(gpu)
    system = platform.system()
    if system == "Darwin":
        report = _run("system_profiler", "SPDisplaysDataType", "-detailLevel", "mini")
        for line in report.splitlines():
            if "Chipset Model:" in line:
                model = line.split(":", 1)[1].strip()
                vendor = "AMD" if "AMD" in model or "Radeon" in model else "Apple"
                gpus.append({"vendor": vendor, "model": model[:256]})
    elif system == "Windows":
        report = _run(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
        )
        for line in report.splitlines():
            model = line.strip()
            if "amd" in model.casefold() or "radeon" in model.casefold():
                gpus.append({"vendor": "AMD", "model": model[:256]})
            elif not nvidia and "nvidia" in model.casefold():
                gpus.append({"vendor": "NVIDIA", "model": model[:256]})
    else:
        for line in _run("lspci").splitlines():
            lower = line.casefold()
            if not any(
                kind in lower for kind in ("vga compatible", "3d controller", "display controller")
            ):
                continue
            if "amd" in lower or "advanced micro devices" in lower:
                gpus.append({"vendor": "AMD", "model": line[:256]})
            elif not nvidia and "nvidia" in lower:
                gpus.append({"vendor": "NVIDIA", "model": line[:256]})
    return {"gpus": gpus[:16]}


def _executables(names: tuple[str, ...]) -> JsonObject:
    return {name: True for name in names if shutil.which(name) is not None}


def _environment() -> JsonObject:
    tools = _executables(("conda", "node", "docker", "podman", "git", "srun"))
    if tools.pop("srun", False):
        tools["slurm"] = True
    tools["python"] = ".".join(str(number) for number in sys.version_info[:3])
    return tools


def _browsers() -> JsonObject:
    browsers = _executables(("firefox", "chromium", "google-chrome", "msedge", "safari"))
    if platform.system() == "Darwin":
        for name in ("Safari", "Google Chrome", "Firefox", "Microsoft Edge"):
            if (Path("/Applications") / f"{name}.app").is_dir():
                browsers[name] = True
    elif platform.system() == "Windows":
        root = os.environ.get("ProgramFiles")
        if root:
            for name, relative in {
                "Google Chrome": "Google/Chrome/Application/chrome.exe",
                "Firefox": "Mozilla Firefox/firefox.exe",
                "Microsoft Edge": "Microsoft/Edge/Application/msedge.exe",
            }.items():
                if (Path(root) / relative).is_file():
                    browsers[name] = True
    return browsers


def _display() -> JsonObject:
    import psutil

    if platform.system() == "Windows":
        desktop = os.environ.get("SESSIONNAME", "").casefold() not in ("", "services")
    elif platform.system() == "Darwin":
        desktop = bool(os.environ.get("TERM_PROGRAM") or os.environ.get("DISPLAY"))
    else:
        desktop = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    return {"desktop": desktop, "mains": battery is None or battery.power_plugged}


def _network() -> JsonObject:
    import psutil

    interfaces: list[JsonValue] = []
    for name, addresses in list(psutil.net_if_addrs().items())[:32]:
        members: list[JsonValue] = [
            addr.address
            for addr in addresses[:12]
            if addr.family in (socket.AF_INET, socket.AF_INET6)
        ]
        if members:
            interfaces.append({"name": name, "addresses": members})
    return {"interfaces": interfaces}


_COLLECT: dict[str, Callable[[], JsonObject]] = {
    "system": _system,
    "processor_memory": _processor,
    "storage": _storage,
    "accelerators": _accelerators,
    "environment": _environment,
    "browsers": _browsers,
    "agents_models": lambda: _executables(("claude", "codex", "ollama")),
    "display_power": _display,
    "network": _network,
}


def _probe_errors() -> tuple[type[Exception], ...]:
    # Collectors that don't use platform metrics need no psutil on their happy path.
    import psutil

    return (OSError, psutil.Error)


def collect_inventory(excluded: Collection[str]) -> JsonObject:
    inventory: JsonObject = {}
    for name, collect in _COLLECT.items():
        if name in excluded:
            continue
        try:
            inventory[name] = collect()
        except _probe_errors():
            inventory[name] = {}
    return inventory
