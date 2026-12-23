"""An offline, digest-pinned Docker adapter. No host execution fallback."""

import asyncio
import re
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from ..files import OperationError
from ..quiet import NO_WINDOW

ACTIONS = ["workspace.read", "reply"]


def supported(command: list[str]) -> bool:
    return bool(
        command
        and re.fullmatch(r"[a-z0-9][a-z0-9./:_-]{0,200}@sha256:[a-f0-9]{64}", command[0])
        and shutil.which("docker")
    )


def require(command: list[str], tier: str, args: dict[str, object]) -> None:
    if (
        args.get("expected_tier") != tier
        or args.get("allowed_actions") != ACTIONS
        or not supported(command)
    ):
        raise OperationError(
            "forbidden", "This tier requires task approval and a pinned offline image"
        )


def argv(command: list[str], root: Path, name: str) -> list[str]:
    source = str(root.resolve(strict=True))
    if any(c in source for c in ',"\r\n') or not supported(command):
        raise OperationError("forbidden", "Invalid container configuration")
    return [
        "docker",
        "run",
        "--rm",
        "--interactive",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=128",
        "--memory=2g",
        "--cpus=2",
        "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=64m",
        "--workdir=/workspace",
        "--mount",
        f"type=bind,src={source},dst=/workspace,readonly,bind-propagation=rprivate",
        *command,
    ]


@asynccontextmanager
async def isolated(command: list[str], root: Path) -> AsyncIterator[list[str]]:
    name = "mantle-offline-" + uuid4().hex
    invocation = argv(command, root, name)
    try:
        yield invocation
    finally:
        # The Docker client being killed does not imply the container exited.
        cleanup = await asyncio.create_subprocess_exec(
            "docker",
            "rm",
            "--force",
            name,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
        try:
            await asyncio.wait_for(cleanup.wait(), timeout=10)
        except TimeoutError:
            cleanup.kill()
            await cleanup.wait()
            raise OperationError("timeout", "Container cleanup timed out") from None
