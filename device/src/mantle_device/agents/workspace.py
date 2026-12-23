"""Per-run Git branches. Retain the worktree for inspection even on failure."""

import asyncio
import hashlib
import re
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from ..files import OperationError
from ..quiet import NO_WINDOW
from ..storage import atomic_write


async def _git(cwd: Path, *args: str, output: bool = False) -> bytes:
    process = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE if output else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    try:
        async with asyncio.timeout(60):
            data = b""
            if process.stdout:
                chunks = []
                size = 0
                while part := await process.stdout.read(65536):
                    size += len(part)
                    if size > 8 * 1024 * 1024:
                        raise OperationError("validation_failed", "Patch exceeds 8 MiB")
                    chunks.append(part)
                data = b"".join(chunks)
            if await process.wait() != 0:
                raise OperationError("state_conflict", "Git workspace operation failed")
            return data
    except TimeoutError:
        raise OperationError("timeout", "Git workspace timed out") from None
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        # An over-limit stdout may be paused at its buffer limit, blocking wait().
        if process.stdout:
            while await process.stdout.read(65536):
                continue
        await process.wait()


@dataclass(frozen=True, slots=True)
class Workspace:
    root: Path
    key: str
    base: str
    delivery: str

    @classmethod
    async def prepare(cls, directory: Path, cwd: Path, key: object, delivery: str) -> "Workspace":
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise OperationError("forbidden", "A bound session is required for isolation")
        repo = (await _git(cwd, "rev-parse", "--show-toplevel", output=True)).decode("utf8").strip()
        if Path(repo).resolve() != cwd or directory.resolve().is_relative_to(cwd):
            raise OperationError(
                "forbidden", "Grant the repository root, outside the device configuration"
            )
        base = (await _git(cwd, "rev-parse", "HEAD", output=True)).decode("ascii").strip()
        folder = directory.resolve() / "worktrees"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        root = folder / key
        if folder.resolve() != folder or root.exists() or root.is_symlink():
            raise OperationError("state_conflict", "Workspace already exists")
        await _git(cwd, "worktree", "add", "-b", "mantle/" + key, str(root), base)
        return cls(root, key, base, delivery)

    def inside(self, raw: object) -> Path:
        if not isinstance(raw, str) or not raw:
            raise OperationError("forbidden", "A workspace path is required")
        path = (self.root / raw).resolve()
        if not path.is_relative_to(self.root) or ".git" in path.relative_to(self.root).parts:
            raise OperationError("forbidden", "Outside the agent workspace")
        return path

    async def finish(self) -> dict[str, str]:
        branch = "mantle/" + self.key
        if (
            await _git(self.root, "branch", "--show-current", output=True)
        ).decode().strip() != branch:
            raise OperationError("state_conflict", "The agent changed branches")
        # No push or implicit publication. Untracked files require local review.
        await _git(self.root, "add", "--update", "--", ".")
        if await _git(self.root, "diff", "--cached", "--name-only", output=True):
            await _git(self.root, "commit", "-m", "Mantle agent " + self.key)
        head = (await _git(self.root, "rev-parse", "HEAD", output=True)).decode("ascii").strip()
        report = {"branch": branch, "commit": head}
        if self.delivery == "patch":
            patch = await _git(self.root, "diff", "--binary", self.base, head, "--", output=True)
            output = self.root.parent / (self.key + ".patch")
            atomic_write(output, patch)
            report["patch"] = output.name
            if patch:
                report["patch_sha256"] = hashlib.sha256(patch).hexdigest()
        return report
