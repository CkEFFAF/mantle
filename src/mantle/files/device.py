"""Bounded, versioned file IO on a connected device. The gateway holds no local file paths."""

import base64
import hashlib
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    StringConstraints,
    ValidationError,
    field_validator,
)

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import JsonObject
from mantle.substrate.shares_protocol import SharedGrant

CHUNK = 512 * 1024
MAX_CONTENT = 4 * 1024 * 1024
type Call = Callable[[str, JsonObject], Awaitable[JsonValue]]
FilePath = Annotated[
    str, StringConstraints(min_length=1, max_length=4096, pattern=r"^[^\x00-\x1f]+$")
]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[str, StringConstraints(max_length=160, pattern=r"^[0-9:-]+$")]
FileName = Annotated[
    str, StringConstraints(min_length=1, max_length=1024, pattern=r"^[^/\\\x00-\x1f]+$")
]


def unavailable() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Device or path unavailable", status_code=404)


def malformed() -> MantleError:
    return MantleError(
        ErrorCode.DEVICE_UNAVAILABLE, "Invalid file response from device", status_code=502
    )


def changed() -> MantleError:
    return MantleError(
        ErrorCode.VERSION_CONFLICT, "The file changed on the device", status_code=409
    )


def _absolute(raw: str) -> PureWindowsPath | PurePosixPath:
    if re.match(r"^[a-zA-Z]:[\\/]", raw):
        p = PureWindowsPath(raw)
        if any(":" in s or s.endswith((" ", ".")) for s in p.parts[1:]):
            raise ValueError
        return p
    if not raw.startswith("/") or raw.startswith("//") or "\\" in raw:
        raise ValueError
    return PurePosixPath(raw)


def validate_path(path: str) -> None:
    try:
        if ".." in _absolute(path).parts or not path.isprintable():
            raise ValueError
    except ValueError:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Use an absolute path without traversal", status_code=422
        ) from None


def shared_access(
    grants: Sequence[SharedGrant],
    user: UUID,
    device: UUID,
    now: datetime,
    path: str,
    operation: str,
) -> tuple[UUID, str | None]:
    """The grant is selected under guest RLS. Never accept an owner or boundary from HTTP."""
    target = _absolute(path)
    for grant in grants:
        if (
            grant.device_id != device
            or grant.grantee_id != user
            or grant.state != "active"
            or grant.revoked_at is not None
            or grant.starts_at is None
            or grant.starts_at > now
            or grant.ends_at is not None
            and grant.ends_at <= now
        ):
            continue
        permission = grant.permissions.get(operation)
        if permission is True:
            return grant.owner_id, None
        if isinstance(permission, list):
            for root in permission:
                if not isinstance(root, str):
                    continue
                try:
                    base = _absolute(root)
                except ValueError:
                    continue
                if (
                    ".." not in base.parts
                    and type(base) is type(target)
                    and target.is_relative_to(base)
                ):
                    return grant.owner_id, root
    raise unavailable()


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class DeviceFileEntry(_Result):
    name: FileName
    kind: Literal["dir", "file", "other"]
    size: int = Field(ge=0, le=2**63 - 1)
    mtime: FiniteFloat = Field(ge=-62135596800, le=253402300799)
    target: FilePath | None = None
    """Where a link leads. Open this path: one that runs through a link is refused."""

    @field_validator("name")
    @classmethod
    def safe_name(cls, value: str) -> str:
        if value in (".", "..") or not value.isprintable():
            raise ValueError("Invalid entry name")
        return value


class DeviceFilePage(_Result):
    path: FilePath
    entries: list[DeviceFileEntry] = Field(max_length=1000)
    next_cursor: FileName | None
    truncated: bool


class DeviceFileStat(DeviceFileEntry):
    path: FilePath
    version: Version
    content_hash: Digest | None
    trust: Literal["untrusted"] = "untrusted"


class DeviceSearchMatch(DeviceFileEntry):
    path: FilePath


class DeviceSearchResult(_Result):
    matches: list[DeviceSearchMatch] = Field(max_length=200)
    truncated: bool
    trust: Literal["untrusted"] = "untrusted"


class _Part(_Result):
    path: FilePath
    offset: int
    size: int = Field(ge=0, le=2**63 - 1)
    version: Version
    data: str = Field(max_length=700_000)
    eof: bool


class _Written(_Result):
    path: FilePath
    written: int = Field(ge=0)


class DeviceFolderMade(_Result):
    path: FilePath


class DeviceFileSaved(_Written):
    content_hash: Digest


def _check[T: _Result](response: type[T], raw: JsonValue) -> T:
    try:
        return response.model_validate(raw)
    except ValidationError:
        raise malformed() from None


def _same(actual: str, expected: str) -> None:
    try:
        if _absolute(actual) != _absolute(expected):
            raise ValueError
    except ValueError:
        raise malformed() from None


def byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The one ``start, end`` (exclusive) a ``Range`` header asks for, or ``None`` for all of it."""
    asked = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", (header or "").strip())
    if asked is None or asked.groups() == ("", ""):
        return None
    first, last = asked.groups()
    if not first:
        start, end = max(0, size - int(last)), size
    else:
        start, end = int(first), min(size, int(last) + 1) if last else size
    if start >= end:
        raise MantleError(
            ErrorCode.RANGE_NOT_SATISFIABLE, "Offset past end of file", status_code=416
        )
    return start, end


class DeviceFileService:
    def __init__(self, call: Call) -> None:
        self.call = call

    async def page(self, path: str, cursor: str | None, limit: int) -> DeviceFilePage:
        page = _check(
            DeviceFilePage,
            await self.call("files.list", {"path": path, "cursor": cursor, "limit": limit}),
        )
        _same(page.path, path)
        try:
            for item in page.entries:
                if item.target is not None and ".." in _absolute(item.target).parts:
                    raise ValueError
        except ValueError:
            raise malformed() from None
        names = [item.name for item in page.entries]
        if (
            len(names) > limit
            or sorted(set(names)) != names
            or (cursor is not None and names and names[0] <= cursor)
            or page.truncated != (page.next_cursor is not None)
            or (
                page.next_cursor is not None
                and (page.next_cursor < max(names or [""]) or page.next_cursor <= (cursor or ""))
            )
        ):
            raise malformed()
        return page

    async def make_folder(self, path: str) -> DeviceFolderMade:
        made = _check(DeviceFolderMade, await self.call("files.mkdir", {"path": path}))
        _same(made.path, path)
        return made

    async def stat(self, path: str, compute: bool) -> DeviceFileStat:
        result = _check(
            DeviceFileStat, await self.call("files.stat", {"path": path, "hash": compute})
        )
        _same(result.path, path)
        if compute and result.kind == "file" and not result.content_hash:
            raise malformed()
        return result

    async def search(self, path: str, query: str, mode: str, limit: int) -> DeviceSearchResult:
        result = _check(
            DeviceSearchResult,
            await self.call(
                "files.search", {"root": path, "query": query, "mode": mode, "limit": limit}
            ),
        )
        if len(result.matches) > limit:
            raise malformed()
        try:
            base = _absolute(path)
            for item in result.matches:
                child = _absolute(item.path)
                if ".." in child.parts or child.name != item.name or not child.is_relative_to(base):
                    raise ValueError
        except ValueError:
            raise malformed() from None
        return result

    async def read(
        self, path: str, offset: int, length: int, version: str | None
    ) -> tuple[bytes, int, str]:
        data = bytearray()
        size: int | None = None
        while len(data) < length:
            wanted = min(CHUNK, length - len(data))
            start = offset + len(data)
            args: JsonObject = {"path": path, "offset": start, "length": wanted}
            if version is not None:
                args["version"] = version
            part = _check(_Part, await self.call("files.read", args))
            _same(part.path, path)
            if (version is not None and version != part.version) or (
                size is not None and size != part.size
            ):
                raise changed()
            size, version = part.size, part.version
            try:
                chunk = base64.b64decode(part.data, validate=True)
            except ValueError:
                raise malformed() from None
            if (
                part.offset != start
                or len(chunk) != min(wanted, size - start)
                or part.eof != (start + len(chunk) == size)
            ):
                raise malformed()
            data.extend(chunk)
            if part.eof:
                break
        if size is None or version is None:
            raise malformed()
        return bytes(data), size, version

    async def stream(self, path: str, start: int, end: int, version: str) -> AsyncIterator[bytes]:
        """One pinned version, piece by piece. A change on the device breaks the stream off."""
        while start < end:
            data, _, _ = await self.read(path, start, min(CHUNK, end - start), version)
            if not data:
                raise changed()
            start += len(data)
            yield data

    async def write(
        self, path: str, base_hash: str, content: bytes, transfer: UUID, *, restart: bool = False
    ) -> DeviceFileSaved:
        if len(content) > MAX_CONTENT:
            raise MantleError(ErrorCode.VALIDATION_FAILED, "File exceeds 4 MiB", status_code=413)
        common: JsonObject = {"path": path, "base_hash": base_hash, "transfer_id": str(transfer)}
        try:
            if restart:
                # A previous gateway may have exited after staging some bytes.
                await self.call("files.write", {**common, "mode": "abort"})
            for offset in range(0, max(1, len(content)), CHUNK):
                chunk = content[offset : offset + CHUNK]
                result = _check(
                    _Written,
                    await self.call(
                        "files.write",
                        {
                            **common,
                            "mode": "stage",
                            "offset": offset,
                            "data": base64.b64encode(chunk).decode("ascii"),
                        },
                    ),
                )
                _same(result.path, path)
                if result.written != len(chunk):
                    raise malformed()
            saved = _check(
                DeviceFileSaved,
                await self.call(
                    "files.write", {**common, "mode": "commit", "offset": len(content)}
                ),
            )
            _same(saved.path, path)
            if (
                saved.written != len(content)
                or saved.content_hash != hashlib.sha256(content).hexdigest()
            ):
                raise malformed()
            return saved
        except BaseException:
            with suppress(MantleError):
                await self.call("files.write", {**common, "mode": "abort"})
            raise
