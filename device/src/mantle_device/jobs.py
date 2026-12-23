"""Translate an approved compute step into one local argv."""

import asyncio
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .files import OperationError
from .quiet import NO_WINDOW

_IMAGE = re.compile(r"[a-z0-9][a-z0-9./:_-]*@sha256:[a-f0-9]{64}")


@dataclass(frozen=True, slots=True)
class Command:
    argv: list[str]
    name: str | None = None

    async def cleanup(self) -> None:
        if self.name is None:
            return
        # The runtime can outlive its client after cancellation.
        try:
            process = await asyncio.create_subprocess_exec(
                self.argv[0],
                "rm",
                "--force",
                self.name,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
        except OSError:
            return
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            process.kill()
            await process.wait()


def command(args: dict[str, Any], cwd: Path) -> Command:
    argv = args.get("argv")
    timeout = args.get("timeout_s", 600)
    if (
        set(args) - {"cwd", "allowed_root", "argv", "container", "image", "timeout_s"}
        or not isinstance(argv, list)
        or not 1 <= len(argv) <= 64
        or any(not isinstance(a, str) or not 1 <= len(a) <= 2048 or "\x00" in a for a in argv)
        or not argv[0].strip()
        or type(timeout) is not int
        or not 1 <= timeout <= 86400
    ):
        raise OperationError("validation_failed", "Invalid compute step")
    if "container" not in args and "image" not in args:
        return Command(argv)
    engine = args.get("container")
    image = args.get("image")
    if (
        engine not in ("docker", "podman")
        or not isinstance(image, str)
        or len(image) > 255
        or not _IMAGE.fullmatch(image)
        or any(c in str(cwd) for c in ',\r\n"')
    ):
        raise OperationError("validation_failed", "Invalid container options")
    executable = shutil.which(engine)
    if not executable or not Path(executable).is_absolute():
        raise OperationError("not_found", "Container runtime unavailable")
    name = "mantle-" + secrets.token_hex(16)
    return Command(
        [
            executable,
            "run",
            "--rm",
            "--name",
            name,
            "--pull=never",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--cpus=2",
            "--memory=2g",
            "--pids-limit=256",
            "--mount",
            f"type=bind,src={cwd},dst=/work",
            "--workdir=/work",
            image,
            *argv,
        ],
        name,
    )
