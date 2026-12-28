"""What differs between machines, kept out of the code (m32 §4.18.1).

One file per device, ``~/.config/mantle-code/machine.json``::

    {"env": {"OMP_NUM_THREADS": "4"}, "path": [],
     "repos": {"my-repo": {"env": {"DATA_DIR": "/data/set"}, "path": ["/opt/envs/a/bin"]}}}

A repository says what it needs in ``mantle.json`` at its root, never where it is::

    {"needs": {"DATA_DIR": "dir", "WEIGHTS": "file", "MODE": "value"}, "check": "python -m my.check"}

The queue worker sets the variables for every run of a pinned commit and refuses to start one whose
needs are not met. ``path`` comes first in PATH, so ``python`` is this device's right environment.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

KINDS = ("dir", "file", "value")
_NAME = re.compile(r"[a-z0-9](?:[a-z0-9_-]|\.(?!\.)){0,63}")
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


class MachineError(Exception):
    """This device is not ready for the repository (message is shown)."""


def folder() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "mantle-code"


def _read(path: Path, what: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise MachineError(f"{what}读不出来，不是有效的 JSON") from None
    if not isinstance(value, dict):
        raise MachineError(f"{what}的格式不对")
    return value


def settings() -> dict[str, Any]:
    return _read(folder() / "machine.json", "本机设置 machine.json ")


def _variable(name: object) -> str:
    # The queue decides the card and the run; a machine must not change either.
    if (
        not isinstance(name, str)
        or not _VARIABLE.fullmatch(name)
        or name.startswith("MANTLE_")
        or name in ("PATH", "CUDA_VISIBLE_DEVICES")
    ):
        raise MachineError(f"本机设置里不能有这个变量：{str(name)[:80]}")
    return name


def save(
    repo: str | None, env: Mapping[str, str | None], path: list[str] | None = None
) -> dict[str, Any]:
    """Change this device's settings, for one repository or (``None``) for all of them."""
    value = settings()
    part = value if repo is None else value.setdefault("repos", {}).setdefault(_repo(repo), {})
    for name, text in env.items():
        if text is None:
            part.setdefault("env", {}).pop(_variable(name), None)
        else:
            part.setdefault("env", {})[_variable(name)] = text
    if path is not None:
        part["path"] = path
    target = folder() / "machine.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    spare = target.with_suffix(".new")
    spare.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    spare.chmod(0o600)
    spare.replace(target)
    return value


def _repo(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise MachineError("仓库名只能用小写字母、数字和 . _ -")
    return name


def run_env(repo: str, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """``base`` with this device's settings for ``repo`` on top; the repository's own win."""
    env = dict(os.environ if base is None else base)
    value = settings()
    repos = value.get("repos", {})
    parts = [value, repos.get(repo, {}) if isinstance(repos, dict) else None]
    for part in parts:
        own = part.get("env", {}) if isinstance(part, dict) else None
        first = part.get("path", []) if isinstance(part, dict) else None
        if not isinstance(own, dict) or not isinstance(first, list):
            raise MachineError("本机设置 machine.json 的格式不对")
        for name, text in own.items():
            text = os.path.expanduser(str(text))
            if name == "PYTHONPATH" and env.get(name):  # the experiment SDK is on it as well
                text = os.pathsep.join([text, env[name]])
            env[_variable(name)] = text
        if first:
            head = [os.path.expanduser(str(p)) for p in first]
            env["PATH"] = os.pathsep.join([*head, env.get("PATH", os.defpath)])
    return env


def manifest(root: Path) -> dict[str, Any]:
    value = _read(root / "mantle.json", "仓库里的 mantle.json ")
    needs = value.get("needs", {})
    if not isinstance(needs, dict) or any(kind not in KINDS for kind in needs.values()):
        raise MachineError("仓库里的 mantle.json 的 needs 只能写 dir、file 或 value")
    if not isinstance(value.get("check", ""), str):
        raise MachineError("仓库里的 mantle.json 的 check 要写成一条命令")
    return value


def missing(root: Path, env: Mapping[str, str]) -> list[str]:
    """What the repository needs and this device does not have. Names only, never values."""
    out = []
    for name, kind in manifest(root).get("needs", {}).items():
        text = env.get(name, "")
        if not text:
            out.append(f"{name}（没设置）")
        elif kind == "dir" and not os.path.isdir(text):
            out.append(f"{name}（目录不存在）")
        elif kind == "file" and not os.path.isfile(text):
            out.append(f"{name}（文件不存在）")
    return out


def ready_env(repo: str, root: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    env = run_env(repo, base)
    lacks = missing(root, env)
    if lacks:
        raise MachineError(f"这台设备还缺 {repo} 需要的设置：" + "、".join(lacks))
    return env


def clone(repo: str) -> Path:
    """This device's copy of a repository of the code hub; made the first time it is needed."""
    data = os.environ.get("XDG_DATA_HOME")
    base = Path(data) if data else Path.home() / ".local" / "share"
    target = base / "mantle-code" / _repo(repo)
    if not (target / ".git").exists():
        _clone(repo, target)
    return target


def _clone(repo: str, target: Path) -> None:
    _repo(repo)
    if target.exists() and any(target.iterdir()):
        raise MachineError("目标目录不是空的")
    try:
        ssh = (folder() / "ssh_command").read_text(encoding="utf-8").strip()
    except OSError:
        raise MachineError("这台设备没有这个仓库，也没有接入代码中心") from None
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        done = subprocess.run(  # noqa: S603
            ["git", "clone", "-q", "-c", f"core.sshCommand={ssh}", f"mantle-code:{repo}.git",
             str(target)],  # noqa: S607
            env={**os.environ, "GIT_SSH_COMMAND": ssh},
            capture_output=True,
            timeout=600,
            check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        raise MachineError(f"从代码中心取 {repo} 没有成功") from None
    if done.returncode != 0:
        raise MachineError(f"从代码中心取 {repo} 没有成功（没有这个仓库、没有权限或连不上）")


def check(repo: str, root: Path) -> int:
    """Needs, then the repository's own check command, exactly as a run would see them."""
    env = ready_env(repo, root)
    command = shlex.split(manifest(root).get("check", ""))
    if not command:
        return 0
    try:
        return subprocess.run(command, cwd=root, env=env, check=False).returncode  # noqa: S603
    except OSError:
        raise MachineError(f"自检命令启动不了：{command[0][:80]}") from None


def look(repo: str, path: str | None = None, rev: str = "origin/HEAD") -> tuple[Path, str, int]:
    """Clone if needed and check one commit in a clean folder, which is removed again."""
    from ._worker import CheckoutError, _git, checkout

    source = Path(os.path.expanduser(path)) if path else clone(repo)
    if not (source / ".git").exists():
        raise MachineError("本机仓库路径不存在或不是 git 仓库")
    if _git(source, "fetch", "--all", "--quiet", timeout=600).returncode != 0:
        raise MachineError("连不上仓库的远程，拿不到最新提交")
    found = _git(source, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}")
    if found.returncode != 0:
        raise MachineError("本机仓库里没有这个提交")
    commit = found.stdout.strip()
    spot = f"chk{os.getpid() % 100000:05d}"
    try:
        root = checkout(str(source), commit, spot, ".")
        return source, commit, check(repo, root)
    except CheckoutError as error:
        raise MachineError(str(error)) from None
    finally:
        _git(source, "worktree", "remove", "--force", str(source / ".mantle" / "runs" / spot))


def script(repo: str, commit: str, workdir: str, command: list[str]) -> str:
    """Shell lines that become ``command`` in a clean folder of ``commit``, with these settings.

    The caller evaluates them, so the command takes the caller's place: a stop from the queue
    reaches the training itself. Only this device's own settings are written out.
    """
    from ._worker import CheckoutError, checkout

    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not command:
        raise MachineError("要写完整的 40 位提交号和一条命令")
    spot = os.environ.get("MANTLE_QUEUE_ITEM") or f"run{os.getpid() % 100000:05d}"
    source = os.environ.get("MANTLE_CODE_PATH") or str(clone(repo))
    try:
        env = ready_env(repo, checkout(source, commit, spot, "."))
        place = checkout(source, commit, spot, workdir)
    except CheckoutError as error:
        raise MachineError(str(error)) from None
    own = [(k, v) for k, v in env.items() if os.environ.get(k) != v]
    lines = [f"export {name}={shlex.quote(text)}" for name, text in own]
    return "\n".join(
        [*_attended(place), f"cd {shlex.quote(str(place))}", *lines, f"exec {shlex.join(command)}"]
    )


def _attended(place: Path) -> list[str]:
    """Shell lines that let this client read along when the worker does not watch ``place``.

    A worker started before 0.4.16 keeps its old code until it is started again: it looks for
    results in another folder, and before 0.4.11 it reads no epochs. The output goes through
    ``tee -p``, which carries on if the reader fails, and the training keeps its own process.
    """
    inside = os.environ.get("MANTLE_QUEUE_ITEM") and os.environ.get("MANTLE_RUN_ID")
    if not inside or Path.cwd().resolve() == place.resolve():
        return []
    package = shlex.quote(str(Path(__file__).resolve().parents[1]))
    reader = (
        f"PYTHONPATH={package} exec {shlex.quote(sys.executable)} -m mantle_sdk "
        f"machine attend {shlex.quote(str(place))}"
    )
    return [
        "if tee -p </dev/null >/dev/null 2>&1; then",
        # The reader keeps the error stream open, so the worker waits for the last results.
        f"exec 9> >({reader} >/dev/null)",
        "exec > >(exec tee -p /dev/fd/9) 2> >(exec tee -p /dev/fd/9 >&2)",
        "exec 9>&-",
        "fi",
    ]


# Works under any queue worker, also one that was started before these settings existed.
_START = 's=$("${MANTLE_PYTHON%/*}/mantle" device sdk machine script "$@") || exit 1; eval "$s"'


def queued(repo: str, commit: str, workdir: str, command: str) -> str:
    """The queue command that runs ``command`` at ``commit`` with the settings of its device."""
    parts = shlex.split(command)
    if not parts:
        raise MachineError("要写一条命令")
    head = ["bash", "-c", _START, repo, repo, "--commit", commit, "--workdir", workdir, "--"]
    return shlex.join([*head, *parts])


def managed(commit: str) -> bool:
    """Whether the repository here says what it needs. Its commit must be where others get it."""
    from ._worker import _git

    here = Path.cwd()
    if _git(here, "cat-file", "-e", f"{commit}:mantle.json").returncode != 0:
        return False
    if not _git(here, "branch", "-r", "--contains", commit).stdout.strip():
        raise MachineError("这个提交还没有推送，GPU 设备拿不到；先 git push 再提交")
    return True


def work_copy(repo: str, target: str) -> str:
    """A working copy to develop in. The clone for runs stays untouched."""
    _clone(repo, Path(os.path.expanduser(target)))
    return os.path.abspath(os.path.expanduser(target))
