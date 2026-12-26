"""Device file operations. The whole filesystem is open until the owner names folders.

File contents never enter the server filesystem.
"""

import base64
import fnmatch
import hashlib
import heapq
import json
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

from pydantic_core import SchemaError, SchemaValidator, core_schema

from .changes import MAX_BYTES, text_change
from .errors import DeviceError
from .errors import OperationError as OperationError
from .storage import _read, atomic_write

CHUNK = 512 * 1024
MAX_TRANSFER = 64 * 1024 * 1024 * 1024
MAX_TEXT = 10 * 1024 * 1024
MAX_SEARCH_BYTES = 64 * 1024 * 1024
MAX_VISITS = 20_000
_TEMP = ".mantle-staged-"
_KERNEL = frozenset({Path("/proc"), Path("/sys"), Path("/dev")})
"""Not files on a disk. A search from above skips them."""
_DIGEST = re.compile(r"[a-f0-9]{64}")

_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)


class _Corrupt(OperationError):
    """A staged copy whose hash does not match its source."""

    def __init__(self) -> None:
        super().__init__("state_conflict", "The copy does not match the source")


def _invalid(message: str) -> OperationError:
    return OperationError("validation_failed", message)


def _changed() -> OperationError:
    return OperationError("version_conflict", "The file changed. Reload before saving.")


def _blocked(granted: bool = False) -> OperationError:
    return OperationError(
        "forbidden",
        "The path is outside the granted folder"
        if granted
        else "The path is outside the allowed folders",
    )


def _denied() -> OperationError:
    return OperationError("forbidden", "The device user cannot access that path")


def _folders(directory: Path, name: str) -> list[Path]:
    try:
        values = json.loads(_read(directory / name, 64 * 1024))
    except FileNotFoundError:
        return []
    except (DeviceError, OSError, ValueError):
        raise _blocked() from None
    if not isinstance(values, list) or not all(
        isinstance(x, str) and Path(x).is_absolute() and ".." not in Path(x).parts for x in values
    ):
        raise _blocked()
    return [Path(x) for x in values]


def whole_filesystem() -> list[Path]:
    """``/``, or every fixed, removable and network drive of a Windows machine."""
    if os.name != "nt":
        return [Path("/")]
    import win32file

    kinds = (win32file.DRIVE_FIXED, win32file.DRIVE_REMOVABLE, win32file.DRIVE_REMOTE)
    mask = win32file.GetLogicalDrives()
    drives = [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]
    return [Path(drive) for drive in drives if win32file.GetDriveType(drive) in kinds]


def chose_folders(directory: Path) -> bool:
    """Whether the owner limited this device. An unreadable list still counts as a limit."""
    return os.path.lexists(directory / "allowed.json")


def allowed_roots(directory: Path) -> list[Path]:
    if not chose_folders(directory):
        return whole_filesystem()
    try:
        return _folders(directory, "allowed.json")
    except OperationError:
        return []


def excluded_roots(directory: Path) -> list[Path]:
    return _folders(directory, "excluded.json")


def _set_folders(file: Path, roots: list[Path]) -> None:
    unique = sorted({str(root.expanduser().resolve()) for root in roots})
    data = json.dumps(unique).encode("utf-8")
    if len(data) > 64 * 1024:
        raise DeviceError("Too many folders")
    atomic_write(file, data)


def set_allowed(directory: Path, roots: list[Path]) -> None:
    _set_folders(directory / "allowed.json", roots)


def allow_everything(directory: Path) -> None:
    (directory / "allowed.json").unlink(missing_ok=True)


def set_excluded(directory: Path, roots: list[Path]) -> None:
    _set_folders(directory / "excluded.json", roots)


def _number(raw: object, lower: int, upper: int) -> int:
    if type(raw) is not int or not lower <= raw <= upper:
        raise _invalid("Invalid range or limit")
    return raw


def _path(raw: object) -> Path:
    if not isinstance(raw, str) or not raw or "\0" in raw or len(raw) > 4096:
        raise _invalid("A path is required")
    p = Path(raw)
    if ".." in p.parts or any(s.casefold().startswith(_TEMP) for s in p.parts):
        raise _blocked()
    if p.parts and p.parts[0] == "~":
        p = p.expanduser()
    if not p.is_absolute():
        raise _invalid("Use an absolute path")
    if os.name == "nt" and (
        not re.fullmatch(r"[A-Za-z]:", p.drive)
        or any(
            ":" in s
            or s.endswith((" ", "."))
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", s)
            for s in p.parts[1:]
        )
    ):
        raise _blocked()
    return p


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


@dataclass(frozen=True)
class Policy:
    roots: list[Path]
    excluded: list[Path]
    grant: Path | None

    @classmethod
    def load(cls, directory: Path, boundary: object) -> "Policy":
        roots = allowed_roots(directory)
        if not roots:
            raise OperationError(
                "forbidden", "No folder is allowed on this device (mantle device allow PATH)"
            )
        return cls(
            roots,
            [directory.resolve(), *excluded_roots(directory)],
            _path(boundary) if boundary is not None else None,
        )

    def follow(self, link: Path) -> tuple[Path, os.stat_result] | None:
        """Where a link leads, if that place may be opened too."""
        try:
            target = link.resolve(strict=True)
            return self.check(str(target)), target.stat()
        except (OSError, RuntimeError, OperationError):
            return None

    def visible(self, path: Path) -> bool:
        return not any(path.is_relative_to(entry) for entry in self.excluded)

    def check(self, raw: object) -> Path:
        path = _path(raw)
        if self.grant is not None and not path.is_relative_to(self.grant):
            raise _blocked(True)
        if os.name == "nt" and path.resolve(strict=False) != path:
            raise _blocked(self.grant is not None)
        if not any(path.is_relative_to(root) for root in self.roots) or not self.visible(path):
            raise _blocked()
        return path


def _pin_windows(path: Path, stack: ExitStack) -> None:
    # Hold the directory against renames until the file operation has finished.
    import pywintypes
    import win32file

    try:
        handle = win32file.CreateFile(
            str(path),
            0,
            win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE,
            None,
            win32file.OPEN_EXISTING,
            win32file.FILE_FLAG_OPEN_REPARSE_POINT | win32file.FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        stack.callback(handle.Close)
        attributes = win32file.GetFileInformationByHandle(handle)[0]
    except pywintypes.error as error:
        if error.winerror in (2, 3):
            raise FileNotFoundError from None
        if error.winerror in (32, 33):
            raise OperationError("forbidden", "Another program is using this folder") from None
        raise _denied() from None
    if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OperationError("forbidden", "The path runs through a link")
    if not attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
        raise _blocked()


@dataclass(frozen=True)
class Folder:
    path: Path
    fd: int | None

    def ref(self, name: str) -> str:
        return name if self.fd is not None else str(self.path / name)

    def info(self, name: str) -> os.stat_result:
        return os.stat(self.ref(name), dir_fd=self.fd, follow_symlinks=False)

    def unlink(self, name: str) -> None:
        os.unlink(self.ref(name), dir_fd=self.fd)

    def open(self, name: str, mode: str, *, granted: bool = False) -> BinaryIO:
        flags = {
            "rb": os.O_RDONLY,
            "xb": os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            "ab": os.O_APPEND | os.O_WRONLY,
        }[mode]
        before = None if mode == "xb" else self.info(name)
        if before is not None and (_linked(before) or not stat.S_ISREG(before.st_mode)):
            raise _blocked(granted)
        fd = os.open(self.ref(name), flags | _FLAGS, 0o600, dir_fd=self.fd)
        try:
            actual = os.fstat(fd)
            if not stat.S_ISREG(actual.st_mode) or (
                before is not None and not os.path.samestat(actual, before)
            ):
                raise _blocked(granted)
            return os.fdopen(fd, mode)
        except BaseException:
            os.close(fd)
            raise

    def replace(self, temp: str, target: str, *, overwrite: bool) -> None:
        if overwrite:
            os.replace(self.ref(temp), self.ref(target), src_dir_fd=self.fd, dst_dir_fd=self.fd)
        else:
            os.link(self.ref(temp), self.ref(target), src_dir_fd=self.fd, dst_dir_fd=self.fd)
            self.unlink(temp)


@contextmanager
def directory_at(path: Path, *, create_below: Path | None = None) -> Iterator[Folder]:
    """Walk without following links. Use the final directory handle for every POSIX operation."""
    with ExitStack() as stack:
        current = Path(path.anchor)
        fd = None
        if os.name == "posix":
            fd = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in path.parts[1:]:
                current = current / part
                if (
                    create_below is not None
                    and current != create_below
                    and current.is_relative_to(create_below)
                ):
                    with suppress(FileExistsError):
                        os.mkdir(part if fd is not None else current, mode=0o700, dir_fd=fd)
                if fd is None:
                    _pin_windows(current, stack)
                else:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = child
            yield Folder(path, fd)
        finally:
            if fd is not None:
                os.close(fd)


def _version(info: os.stat_result) -> str:
    # Windows stat and fstat disagree about ctime (creation vs metadata change).
    change = info.st_ctime_ns if os.name == "posix" else 0
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{change}"


def _entry(name: str, info: os.stat_result) -> dict[str, Any]:
    kind = (
        "dir" if stat.S_ISDIR(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) else "other"
    )
    return {"name": name, "kind": kind, "size": info.st_size, "mtime": info.st_mtime}


def _name_ok(name: str) -> bool:
    return bool(
        name
        and not name.casefold().startswith(_TEMP)
        and name.isprintable()
        and len(name.encode()) <= 1024
        and "\\" not in name
    )


def list_files(path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
    limit = _number(args.get("limit", 1000), 1, 1000)
    links = args.get("links") is True
    cursor = args.get("cursor")
    if cursor is not None and (
        not isinstance(cursor, str) or not _name_ok(cursor) or "/" in cursor
    ):
        raise _invalid("Invalid cursor")
    with (
        directory_at(path) as folder,
        os.scandir(folder.fd if folder.fd is not None else path) as scan,
    ):
        # Keep only one page in memory, even for very large directories.
        names = heapq.nsmallest(
            limit + 1,
            (
                e.name
                for e in scan
                if (cursor is None or e.name > cursor)
                and _name_ok(e.name)
                and policy.visible(path / e.name)
            ),
        )
        rows = []
        for name in names[:limit]:
            try:
                info = folder.info(name)
            except OSError:
                continue
            if not _linked(info):
                rows.append(_entry(name, info))
            elif links and (led := policy.follow(path / name)) is not None:
                # The caller opens the target itself: a path through a link stays refused.
                rows.append({**_entry(name, led[1]), "target": str(led[0])})
    more = len(names) > limit
    return {
        "path": str(path),
        "entries": rows,
        "next_cursor": names[limit - 1] if more else None,
        "truncated": more,
    }


def _hash(handle: BinaryIO) -> str:
    before = os.fstat(handle.fileno())
    digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if _version(os.fstat(handle.fileno())) != _version(before):
        raise _changed()
    return digest


def stat_file(path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
    compute = args.get("hash", False)
    if type(compute) is not bool:
        raise _invalid("Invalid hash option")
    if not path.name:
        raise _invalid("Choose a file or folder on the drive")
    with directory_at(path.parent) as folder:
        info = folder.info(path.name)
        if _linked(info):
            raise _blocked(policy.grant is not None)
        digest = None
        if compute and stat.S_ISREG(info.st_mode):
            with folder.open(path.name, "rb") as handle:
                digest = _hash(handle)
                if _version(os.fstat(handle.fileno())) != _version(info):
                    raise _changed()
    return {
        **_entry(path.name, info),
        "path": str(path),
        "version": _version(info),
        "content_hash": digest,
    }


def make_folder(path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
    """Make one empty folder inside a folder that is there. Nothing existing is touched."""
    _boundary(path, policy)
    if not _name_ok(path.name):
        raise _invalid("Choose another folder name")
    with directory_at(path.parent) as folder:
        os.mkdir(folder.ref(path.name), dir_fd=folder.fd)
    return {"path": str(path)}


def delete_file(path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
    """Remove one file, only while it still has the content the caller expects."""
    expected = args.get("sha256")
    if not isinstance(expected, str) or not _DIGEST.fullmatch(expected) or not path.name:
        raise _invalid("Deleting a file needs its SHA-256")
    with directory_at(path.parent) as folder:
        try:
            folder.info(path.name)
        except FileNotFoundError:
            raise OperationError("not_found", "No such file") from None
        checked = _check_base(folder, path.name, expected)
        if _version(folder.info(path.name)) != _version(checked):
            raise _changed()
        folder.unlink(path.name)
    return {"path": str(path), "deleted": True}


def read_range(
    path: Path, policy: Policy, offset: int, length: int, expected: object = None
) -> tuple[bytes, int, str]:
    """Bytes, file size and version. ``expected`` pins the version the caller started with."""
    with (
        directory_at(path.parent) as folder,
        folder.open(path.name, "rb", granted=policy.grant is not None) as handle,
    ):
        info = os.fstat(handle.fileno())
        version = _version(info)
        if expected is not None and expected != version:
            raise _changed()
        if offset > info.st_size:
            raise OperationError("range_not_satisfiable", "Offset past end of file")
        handle.seek(offset)
        data = handle.read(length)
        if _version(os.fstat(handle.fileno())) != version:
            raise _changed()
    return data, info.st_size, version


def read_file(path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
    offset = _number(args.get("offset", 0), 0, 2**63 - 1)
    length = _number(args.get("length", CHUNK), 0, CHUNK)
    if "version" in args and args["version"] is None:
        raise _changed()
    data, size, version = read_range(path, policy, offset, length, args.get("version"))
    return {
        "path": str(path),
        "size": size,
        "version": version,
        "offset": offset,
        "data": base64.b64encode(data).decode("ascii"),
        "eof": offset + len(data) >= size,
    }


def search(path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
    query = args.get("query")
    mode = args.get("mode", "name")
    limit = _number(args.get("limit", 100), 1, 200)
    if (
        not isinstance(query, str)
        or not 1 <= len(query) <= 256
        or "\0" in query
        or mode not in ("name", "content")
    ):
        raise _invalid("Invalid search")
    regex = None
    if mode == "content":
        try:
            # The Rust engine rejects backreferences and lookaround and avoids backtracking.
            regex = SchemaValidator(
                core_schema.str_schema(pattern=query, regex_engine="rust-regex")
            )
        except SchemaError:
            raise _invalid("Invalid or unsupported regular expression") from None
    pending = [path]
    deadline = time.monotonic() + 10
    visits = total = reply_size = 0
    matches = []
    partial = False
    while pending:
        current = pending.pop()
        try:
            with (
                directory_at(current) as folder,
                os.scandir(folder.fd if folder.fd is not None else current) as scan,
            ):
                for entry in scan:
                    visits += 1
                    if visits > MAX_VISITS or time.monotonic() > deadline:
                        return {"matches": matches, "truncated": True}
                    child = current / entry.name
                    if (
                        not _name_ok(entry.name)
                        or len(str(child)) > 4096
                        or not policy.visible(child)
                    ):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if _linked(info) or child in _KERNEL and child != path:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            pending.append(child)
                        elif not stat.S_ISREG(info.st_mode):
                            continue
                        if regex is None:
                            if not fnmatch.fnmatchcase(entry.name, query):
                                continue
                        else:
                            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_TEXT:
                                continue
                            if total + info.st_size > MAX_SEARCH_BYTES:
                                partial = True
                                continue
                            with folder.open(entry.name, "rb") as source:
                                raw = source.read(info.st_size + 1)
                            total += len(raw)
                            if (
                                len(raw) != info.st_size
                                or b"\0" in raw
                                or not regex.isinstance_python(raw.decode("utf-8-sig"))
                            ):
                                continue
                    except (UnicodeDecodeError, OSError, OperationError):
                        continue
                    reply_size += len(str(child).encode()) + len(entry.name.encode()) + 100
                    if len(matches) >= limit or reply_size > 800_000:
                        return {"matches": matches, "truncated": True}
                    matches.append({**_entry(entry.name, info), "path": str(child)})
        except (OSError, OperationError):
            if current == path:
                raise
            partial = True
    return {"matches": matches, "truncated": partial}


@dataclass
class _Stage:
    target: Path
    name: str
    overwrite: bool
    base: str | None
    grant: Path | None
    version: str
    touched: float
    tail_hash: str | None = None
    source: str | None = None
    """The source file's version this staged copy was taken from, so a resumed copy can
    tell whether its staged bytes still belong to the same source (M6-05)."""
    checked: tuple[str, str] | None = None
    """(version, SHA-256) of the whole staged copy, hashed before taking the lock."""


def _check_base(folder: Folder, name: str, base: str) -> os.stat_result:
    try:
        with folder.open(name, "rb") as current:
            before = os.fstat(current.fileno())
            if _hash(current) != base or _version(folder.info(name)) != _version(before):
                raise _changed()
            return before
    except FileNotFoundError:
        raise _changed() from None


def _commit(
    folder: Folder, stage: _Stage, size: int, expected: str | None = None
) -> dict[str, Any]:
    path = stage.target
    result: dict[str, Any] = {"path": str(path), "written": size}
    if expected is not None:
        # The copy must match the source byte for byte before it replaces anything.
        with folder.open(stage.name, "rb") as handle:
            if _version(os.fstat(handle.fileno())) != stage.version:
                raise _changed()
            result["content_hash"] = (
                stage.checked[1]
                if stage.checked is not None and stage.checked[0] == stage.version
                else _hash(handle)
            )
        if result["content_hash"] != expected:
            raise _Corrupt
    if stage.base is not None:
        with folder.open(stage.name, "rb") as handle:
            if _version(os.fstat(handle.fileno())) != stage.version:
                raise _changed()
            result["content_hash"] = _hash(handle)
            original = _check_base(folder, path.name, stage.base)
            if folder.fd is not None:
                os.fchmod(handle.fileno(), stat.S_IMODE(original.st_mode) & 0o777)
                stage.version = _version(os.fstat(handle.fileno()))
        if _version(folder.info(path.name)) != _version(original):
            raise _changed()
    if _version(folder.info(stage.name)) != stage.version:
        raise _changed()
    folder.replace(stage.name, path.name, overwrite=stage.overwrite)
    return result


def _boundary(path: Path, policy: Policy) -> Path:
    """The allowed folder below which missing parents may be created."""
    if path in policy.roots or path == policy.grant or not path.name:
        raise _blocked()
    boundary = max((p for p in policy.roots if path.is_relative_to(p)), key=lambda p: len(p.parts))
    if policy.grant and policy.grant.is_relative_to(boundary):
        boundary = policy.grant
    return boundary


@contextmanager
def _refusals(args: dict[str, Any]) -> Iterator[None]:
    """Turn system errors into answers that name no path."""
    try:
        yield
    except FileNotFoundError:
        raise OperationError("not_found", "No such file or folder") from None
    except FileExistsError:
        raise OperationError("already_exists", "The file already exists") from None
    except PermissionError:
        if args.get("allowed_root") is not None:
            raise _blocked(True) from None
        raise _denied() from None
    except (NotADirectoryError, IsADirectoryError):
        raise _blocked(args.get("allowed_root") is not None) from None
    except (OSError, ValueError, OverflowError):
        raise OperationError("forbidden", "The device could not access this path") from None


@dataclass
class DeviceFiles:
    directory: Path
    staged: dict[UUID, _Stage] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def close(self, *, expired_only: bool = False, reconnect: bool = False) -> None:
        with self._lock:
            for key, stage in list(self.staged.items()):
                if (
                    expired_only or (reconnect and stage.tail_hash is not None)
                ) and time.monotonic() - stage.touched < 600:
                    continue
                with suppress(OSError, OperationError):
                    with directory_at(stage.target.parent) as folder:
                        if _version(folder.info(stage.name)) == stage.version:
                            folder.unlink(stage.name)
                del self.staged[key]

    def run(self, op: str, args: dict[str, Any]) -> object:
        with _refusals(args):
            policy = Policy.load(self.directory, args.get("allowed_root"))
            path = policy.check(args.get("root" if op == "files.search" else "path"))
            if op == "files.write":
                self.close(expired_only=True)
                if args.get("mode") == "commit":
                    self._prehash(args)
                with self._lock:
                    return self._write(path, policy, args)
            return {
                "files.list": list_files,
                "files.stat": stat_file,
                "files.read": read_file,
                "files.search": search,
                "files.delete": delete_file,
                "files.mkdir": make_folder,
            }[op](path, policy, args)

    def _prehash(self, args: dict[str, Any]) -> None:
        """Hash a finished copy without holding the lock: a large one takes minutes."""
        try:
            stage = self.staged.get(UUID(str(args.get("transfer_id"))))
        except ValueError:
            return
        if stage is None or args.get("sha256") is None:
            return
        with (
            suppress(OSError, OperationError),
            directory_at(stage.target.parent) as folder,
            folder.open(stage.name, "rb") as handle,
        ):
            version = _version(os.fstat(handle.fileno()))
            # Another copy must not clear this one as abandoned while it is being read.
            stage.touched = time.monotonic() + 3600
            try:
                stage.checked = (version, _hash(handle))
            finally:
                stage.touched = time.monotonic()

    def block(self, args: dict[str, Any], offset: int, length: int) -> bytes:
        """Part of the pinned version of a file, for a direct copy (m23 §4)."""
        with _refusals(args):
            policy = Policy.load(self.directory, args.get("allowed_root"))
            data, size, _ = read_range(
                policy.check(args.get("path")), policy, offset, length, args.get("version")
            )
            if size != args.get("size") or len(data) != length:
                raise _changed()
            return data

    def receive(self, args: dict[str, Any], offset: int, data: bytes) -> list[str]:
        """Stage bytes of a direct copy. The chunk hashes count once ``flush`` has run."""
        hashes = [
            hashlib.sha256(data[start : start + CHUNK]).hexdigest()
            for start in range(0, len(data), CHUNK)
        ]
        with _refusals(args), self._lock:
            policy = Policy.load(self.directory, args.get("allowed_root"))
            path = policy.check(args.get("path"))
            with directory_at(path.parent, create_below=_boundary(path, policy)) as folder:
                self._transfer(
                    folder,
                    path,
                    policy.grant,
                    "stage",
                    None,
                    data,
                    {
                        "transfer_id": args.get("transfer_id"),
                        "offset": offset,
                        "overwrite": args.get("overwrite"),
                        "source_version": args.get("version"),
                        "sync": False,
                    },
                )
            self.staged[UUID(str(args["transfer_id"]))].tail_hash = hashes[-1]
        return hashes

    def flush(self, args: dict[str, Any]) -> None:
        stage = self.staged.get(UUID(str(args["transfer_id"])))
        if stage is None:
            raise _invalid("Missing transfer")
        with (
            _refusals(args),
            directory_at(stage.target.parent) as folder,
            folder.open(stage.name, "ab") as handle,
        ):
            os.fsync(handle.fileno())

    def _write(self, path: Path, policy: Policy, args: dict[str, Any]) -> dict[str, Any]:
        try:
            data = base64.b64decode(str(args.get("data", "")), validate=True)
        except ValueError:
            raise _invalid("Data must be base64") from None
        if len(data) > CHUNK:
            raise _invalid("Write at most 512 KiB at a time")
        base = args.get("base_hash")
        mode = args.get("mode", "replace" if base is not None else "create")
        if base is not None and (not isinstance(base, str) or not _DIGEST.fullmatch(base)):
            raise _invalid("Invalid base hash")
        boundary = _boundary(path, policy)
        with directory_at(path.parent, create_below=boundary if base is None else None) as folder:
            if args.get("transfer_id") is not None:
                return self._transfer(folder, path, policy.grant, mode, base, data, args)
            if mode not in ("create", "overwrite", "append", "replace") or (mode == "replace") != (
                base is not None
            ):
                raise _invalid("Invalid write mode or missing base hash")
            try:
                info = folder.info(path.name)
            except FileNotFoundError:
                info = None
            if info is not None and (_linked(info) or not stat.S_ISREG(info.st_mode)):
                raise _blocked(policy.grant is not None)
            change: dict[str, Any] = {}
            if args.get("diff") is True and mode != "replace":
                before = None
                if info is not None:
                    with folder.open(path.name, "rb") as handle:
                        before = handle.read(MAX_BYTES + 1)
                change = {"change": text_change(path, mode, before, data)}
            if mode in ("append", "create"):
                with folder.open(path.name, "ab" if mode == "append" and info else "xb") as handle:
                    handle.write(data)
                return {"path": str(path), "written": len(data), **change}
            name = _TEMP + secrets.token_hex(16)
            with folder.open(name, "xb") as handle:
                try:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                    handle.close()
                    stage = _Stage(
                        path,
                        name,
                        True,
                        base,
                        policy.grant,
                        _version(folder.info(name)),
                        time.monotonic(),
                    )
                    return {**_commit(folder, stage, len(data)), **change}
                finally:
                    handle.close()
                    with suppress(FileNotFoundError):
                        folder.unlink(name)

    def _transfer(
        self,
        folder: Folder,
        path: Path,
        grant: Path | None,
        mode: object,
        base: str | None,
        data: bytes,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            key = UUID(str(args["transfer_id"]))
        except ValueError:
            raise _invalid("Invalid transfer id") from None
        stage = self.staged.get(key)
        if stage and (stage.target != path or stage.base != base or stage.grant != grant):
            raise _invalid("The transfer destination or base changed")
        if mode == "abort":
            if stage:
                if _version(folder.info(stage.name)) == stage.version:
                    folder.unlink(stage.name)
                del self.staged[key]
            return {"path": str(path), "written": 0}
        if mode == "status":
            # How much of this transfer is staged, for a copy resuming after an interruption.
            if stage is None:
                return {"path": str(path), "offset": 0, "source": None}
            info = folder.info(stage.name)
            if _version(info) != stage.version:
                raise _changed()
            stage.touched = time.monotonic()
            return {
                "path": str(path),
                "offset": info.st_size,
                "source": stage.source,
                "chunk_sha256": stage.tail_hash,
            }
        if mode == "rewind":
            # A direct copy stages ahead of its receipts. Drop what was never confirmed.
            if stage is None:
                raise _invalid("Missing transfer")
            keep = _number(args.get("offset"), 0, MAX_TRANSFER)
            info = folder.info(stage.name)
            if _version(info) != stage.version or keep > info.st_size or keep % CHUNK:
                raise _changed()
            with folder.open(stage.name, "ab") as handle:
                handle.truncate(keep)
                handle.flush()
                os.fsync(handle.fileno())
            with folder.open(stage.name, "rb") as handle:
                handle.seek(max(0, keep - CHUNK))
                stage.tail_hash = hashlib.sha256(handle.read(CHUNK)).hexdigest()
            stage.version = _version(folder.info(stage.name))
            stage.touched = time.monotonic()
            return {"path": str(path), "offset": keep, "chunk_sha256": stage.tail_hash}
        expected = args.get("sha256")
        if expected is not None and (
            mode != "commit" or not isinstance(expected, str) or not _DIGEST.fullmatch(expected)
        ):
            raise _invalid("Invalid content hash")
        chunk_hash = args.get("chunk_sha256")
        if chunk_hash is not None and (
            mode != "stage"
            or not isinstance(chunk_hash, str)
            or not _DIGEST.fullmatch(chunk_hash)
            or hashlib.sha256(data).hexdigest() != chunk_hash
        ):
            raise OperationError("corrupt", "The transfer chunk failed verification")
        source = args.get("source_version")
        if source is not None and (not isinstance(source, str) or len(source) > 200):
            raise _invalid("Invalid source version")
        offset = _number(args.get("offset"), 0, MAX_TRANSFER)
        if (
            mode not in ("stage", "commit")
            or (mode == "commit" and data)
            or offset + len(data) > MAX_TRANSFER
        ):
            raise _invalid("Invalid transfer chunk")
        if not stage and mode == "stage" and offset == 0:
            if len(self.staged) >= 32:
                raise OperationError("rate_limited", "Too many active transfers")
            if base is not None:
                _check_base(folder, path.name, base)
            name = _TEMP + secrets.token_hex(16)
            with folder.open(name, "xb"):
                pass
            stage = _Stage(
                path,
                name,
                base is not None or args.get("overwrite") is True,
                base,
                grant,
                _version(folder.info(name)),
                time.monotonic(),
                source=source,
            )
            self.staged[key] = stage
        if stage is None:
            raise _invalid("Missing transfer")
        info = folder.info(stage.name)
        if info.st_size != offset or _version(info) != stage.version:
            raise _invalid("The transfer offset changed")
        if mode == "stage":
            with folder.open(stage.name, "ab") as handle:
                handle.write(data)
                handle.flush()
                if args.get("sync", True):
                    os.fsync(handle.fileno())
            stage.tail_hash = chunk_hash
            stage.version = _version(folder.info(stage.name))
            stage.touched = time.monotonic()
            if chunk_hash is not None:
                return {"path": str(path), "written": len(data), "chunk_sha256": chunk_hash}
            return {"path": str(path), "written": len(data)}
        try:
            result = _commit(folder, stage, offset, expected)
        except _Corrupt:
            # Corrupt bytes are useless for a resume: start the next attempt afresh.
            with suppress(OSError):
                folder.unlink(stage.name)
            del self.staged[key]
            raise
        del self.staged[key]
        return result
