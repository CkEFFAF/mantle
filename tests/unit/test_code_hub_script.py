"""The code hub's access rules (m32 §4.18.1), run through real git without sshd."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

HUB = Path(__file__).parents[2] / "scripts" / "code-hub" / "mantle-code-hub"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI{} someone@example"

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git is needed")


class Hub:
    def __init__(self, root: Path) -> None:
        self.root = root
        user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True)
        self.env = {
            **os.environ,
            "MANTLE_CODE_ROOT": str(root),
            "MANTLE_CODE_USER": user.stdout.strip(),
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        (root / ".ssh").mkdir(parents=True)
        (root / "repos").mkdir()
        (root / ".ssh" / "authorized_keys").touch()

    def run(self, *args: str, stdin: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(HUB), *args],
            input=stdin,
            env={**self.env, **env},
            capture_output=True,
            text=True,
            check=False,
        )

    def serve(self, mode: str, only: str, asked: str) -> subprocess.CompletedProcess[str]:
        return self.run("serve", "gpu", mode, only, SSH_ORIGINAL_COMMAND=asked)

    def git(self, cwd: Path, mode: str, *args: str) -> subprocess.CompletedProcess[str]:
        """git over a stand-in for ssh: drop the host, hand the command to ``serve``."""
        fake = self.root / f"ssh-{mode}"
        fake.write_text(
            f'#!/bin/sh\nshift\nSSH_ORIGINAL_COMMAND="$*" exec sh {HUB} serve gpu {mode} all\n'
        )
        fake.chmod(0o755)
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=cwd,
            env={**self.env, "GIT_SSH": str(fake), "GIT_SSH_VARIANT": "simple"},
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture
def hub(tmp_path: Path) -> Hub:
    return Hub(tmp_path / "hub")


def test_write_read_and_history_is_kept(hub: Hub, tmp_path: Path) -> None:
    assert hub.run("repo", "any-project").returncode == 0
    work = tmp_path / "work"
    work.mkdir()
    hub.git(work, "write", "init", "-q", "-b", "main")
    hub.git(work, "write", "commit", "-q", "--allow-empty", "-m", "one")
    url = "mantle-code:any-project.git"
    assert hub.git(work, "write", "push", "-q", url, "main").returncode == 0
    refused = hub.git(work, "read", "push", "-q", url, "main:other")
    assert refused.returncode != 0 and "may only read" in refused.stderr
    assert hub.git(tmp_path, "read", "clone", "-q", url, "copy").returncode == 0
    hub.git(work, "write", "commit", "-q", "--amend", "--allow-empty", "-m", "rewritten")
    assert hub.git(work, "write", "push", "-q", "--force", url, "main").returncode != 0
    assert hub.git(work, "write", "push", "-q", url, ":main").returncode != 0


@pytest.mark.parametrize(
    "asked",
    [
        "",
        "sh",
        "git-upload-pack '../../etc'",
        "git-upload-pack '/etc/passwd'",
        "git-upload-pack 'a'; id; echo 'b'",
        "git-upload-pack '$(id)'",
        "git-upload-pack '--help'",
        "git-upload-archive 'a'",
        "git-upload-pack 'missing'",
    ],
)
def test_nothing_but_git_transfers(hub: Hub, asked: str) -> None:
    hub.run("repo", "a")
    result = hub.serve("write", "all", asked)
    assert result.returncode == 1 and result.stdout == ""


def test_a_device_sees_only_its_repositories(hub: Hub) -> None:
    hub.run("repo", "a")
    hub.run("repo", "b")
    assert "no such repository" in hub.serve("read", "a", "git-upload-pack 'b.git'").stderr
    assert "no such repository" not in hub.serve("read", "a", "git-upload-pack 'a.git'").stderr


def test_devices_are_added_changed_and_dropped(hub: Hub) -> None:
    keys = hub.root / ".ssh" / "authorized_keys"
    assert hub.run("key", "gpu-1", "write", stdin=KEY.format("one")).returncode == 0
    assert hub.run("key", "gpu-1", "read", "a,b", stdin=KEY.format("one")).returncode == 0
    assert hub.run("key", "gpu-2", "read", stdin=KEY.format("two")).returncode == 0
    lines = keys.read_text().splitlines()
    assert len(lines) == 2 and all(",restrict ssh-ed25519 " in line for line in lines)
    assert "device gpu-1 read a,b" in hub.run("list").stdout
    assert hub.run("key", "gpu-3", "read", stdin=KEY.format("two")).returncode == 1
    assert hub.run("drop", "gpu-1").returncode == 0
    assert "gpu-1" not in keys.read_text() and "gpu-2" in keys.read_text()


@pytest.mark.parametrize("bad", ["", "../x", "a b", 'a"b', "a.git", "-x", ".x", "A", "x" * 65])
def test_bad_names_and_keys_are_refused(hub: Hub, bad: str) -> None:
    assert hub.run("repo", bad).returncode == 1
    assert hub.run("key", bad, "read", stdin=KEY.format("one")).returncode == 1
    assert hub.run("key", "ok", "read", stdin='command="sh" ssh-ed25519 AAAA').returncode == 1
    assert (hub.root / ".ssh" / "authorized_keys").read_text() == ""


def test_the_key_line_works_as_sshd_runs_it(hub: Hub) -> None:
    """sshd hands the line's command to a shell in the account's folder."""
    hub.run("repo", "a")
    assert hub.run("repo", "all").returncode == 1
    script = hub.root / "hub"
    shutil.copy(HUB, script)
    hub.run("key", "gpu", "read", stdin=KEY.format("one"), MANTLE_CODE_SELF=script.as_posix())
    line = (hub.root / ".ssh" / "authorized_keys").read_text()
    result = subprocess.run(
        ["sh", "-c", line.split('"')[1]],
        cwd=hub.root,
        env={**hub.env, "SSH_ORIGINAL_COMMAND": "git-upload-pack 'a.git'"},
        input="0000",
        capture_output=True,
        text=True,
        check=False,
    )
    # Some Git versions advertise capabilities even when there are no refs.
    # Compare the entire reply with the same Git serving the empty repo directly.
    repo = hub.root / "repos" / "a.git"
    refs = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref"], env=hub.env, capture_output=True, check=True
    )
    assert refs.stdout == refs.stderr == b""
    direct = subprocess.run(
        ["git", "upload-pack", str(repo)],
        cwd=hub.root,
        env=hub.env,
        input="0000",
        capture_output=True,
        text=True,
        check=True,
    )
    assert direct.stdout.endswith("0000") and direct.stderr == ""
    assert (result.returncode, result.stdout, result.stderr) == (0, direct.stdout, "")
