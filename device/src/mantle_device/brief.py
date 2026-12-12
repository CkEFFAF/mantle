"""Deliver a brief for exactly one prompt to a locally configured non-MCP agent."""

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path


class BriefUnavailable(Exception):
    """The private handoff file could not be created in the approved workspace."""


@contextmanager
def _temporary_brief(cwd: Path, inside: Callable[[object], Path], text: str) -> Iterator[None]:
    folder = cwd / ".mantle"
    target = folder / "context.md"
    directory_fd = None
    original = None
    created = False
    try:
        if inside(str(cwd)) != cwd or inside(str(folder)) != folder:
            raise BriefUnavailable
        try:
            folder.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass
        if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            raise BriefUnavailable
        original = folder.stat(follow_symlinks=False)
        if inside(str(target)) != target:
            raise BriefUnavailable
        name: str | Path = target
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if os.name == "posix":
            directory_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if not os.path.samestat(original, os.fstat(directory_fd)):
                raise BriefUnavailable
            name = target.name
            flags |= os.O_NOFOLLOW
        elif os.name == "nt":
            flags |= os.O_BINARY
        fd = os.open(name, flags, 0o600, dir_fd=directory_fd)
        identity = os.fstat(fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                if inside(str(target)) != target or not os.path.samestat(
                    original, folder.stat(follow_symlinks=False)
                ):
                    raise BriefUnavailable
                stream.write(text.encode("utf-8"))
                stream.flush()
                yield
        finally:
            # The agent may have replaced the file or moved the directory.
            with suppress(FileNotFoundError):
                if (
                    directory_fd is not None
                    or (
                        not folder.is_symlink()
                        and not folder.is_junction()
                        and os.path.samestat(original, folder.stat(follow_symlinks=False))
                    )
                ) and os.path.samestat(
                    identity, os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                ):
                    os.unlink(name, dir_fd=directory_fd)
    except (OSError, ValueError, RuntimeError):
        raise BriefUnavailable from None
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
        if created and original is not None:
            with suppress(OSError):
                if os.path.samestat(original, folder.stat(follow_symlinks=False)):
                    folder.rmdir()


@contextmanager
def brief_prompt(
    cwd: Path, inside: Callable[[object], Path], prompt: str, brief: str, *, via_file: bool
) -> Iterator[str]:
    if not brief:
        yield prompt
    elif via_file:
        with _temporary_brief(cwd, inside, brief):
            yield (
                "Read .mantle/context.md for context from Mantle before this request.\n\n" + prompt
            )
    else:
        yield brief + "\n\n" + prompt
