"""Read only session-named, digest-matched delivery artifacts, never caller paths."""

import base64
import hashlib
import os
import re
import stat
from pathlib import Path
from threading import Lock

from .. import features
from ..files import OperationError, directory_at

FEATURE = features.AGENT_PATCH
CHUNK = 512 * 1024
LIMIT = 8 * 1024 * 1024


_READER = Lock()


def _check(info: os.stat_result, original: os.stat_result | None = None) -> None:
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (
            original is not None
            and (info.st_size != original.st_size or not os.path.samestat(info, original))
        )
    ):
        raise ValueError


def _read(directory: Path, key: str, offset: int, digest: str) -> dict[str, object]:
    root = directory.resolve(strict=True) / "worktrees"
    name = key + ".patch"
    parent = root.lstat()
    if not stat.S_ISDIR(parent.st_mode) or root.is_junction():
        raise ValueError
    with directory_at(root) as folder:
        # POSIX uses the pinned directory fd. Windows holds non-delete-share handles.
        actual = os.fstat(folder.fd) if folder.fd is not None else root.lstat()
        if not os.path.samestat(parent, actual):
            raise ValueError
        info = folder.info(name)
        _check(info)
        if not offset < info.st_size <= LIMIT:
            raise ValueError
        with folder.open(name, "rb") as stream:
            _check(os.fstat(stream.fileno()), info)
            data = stream.read(LIMIT + 1)
            _check(os.fstat(stream.fileno()), info)
            _check(folder.info(name), info)
            if not os.path.samestat(parent, root.lstat()):
                raise ValueError
    if len(data) != info.st_size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError
    return {
        "size": len(data),
        "offset": offset,
        "data": base64.b64encode(data[offset : offset + CHUNK]).decode("ascii"),
    }


def read(directory: Path, args: dict[str, object]) -> dict[str, object]:
    key = args.get("session_key")
    offset = args.get("offset")
    digest = args.get("sha256")
    if (
        set(args) != {"session_key", "offset", "sha256"}
        or not isinstance(key, str)
        or not re.fullmatch("[0-9a-f]{32}", key)
        or not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or type(offset) is not int
        or not 0 <= offset < LIMIT
        or offset % CHUNK
    ):
        raise OperationError("validation_failed", "Invalid patch request")
    if not _READER.acquire(blocking=False):
        raise OperationError("state_conflict", "Patch reader busy")
    try:
        return _read(directory, key, offset, digest)
    except (OSError, ValueError, RuntimeError, OperationError):
        raise OperationError("not_found", "Verified patch unavailable") from None
    finally:
        _READER.release()
