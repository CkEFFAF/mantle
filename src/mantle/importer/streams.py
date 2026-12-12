"""Bounded archive readers. Never extract entries or use their names as filesystem paths."""

import re
import stat
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import BinaryIO, cast
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import ijson  # type: ignore[import-untyped]
from ijson.common import ObjectBuilder  # type: ignore[import-untyped]

from mantle.substrate.imports_protocol import MAX_FILE, ImportErrorCode

MAX_EXPANDED = 10 * 1024**3
MAX_ENTRIES = 1_000_000
MAX_DEPTH = 64
MAX_ENTITY = 8 * 1024**2
MAX_TOKEN = 1024**2
_DETECT = re.compile(rb'["\\{}\[\],:]')
type Raw = dict[str, object]


class Guarded:
    """Bound a single token before it can grow inside the incremental parser."""

    def __init__(self, source: BinaryIO):
        self.source = source
        self.string = False
        self.escape = False
        self.length = 0
        self.depth = 0

    def read(self, count: int) -> bytes:
        data = self.source.read(min(count, 65536))
        previous = 0
        for match in _DETECT.finditer(data):
            self.length += match.end() - previous
            if self.length > MAX_TOKEN:
                raise ImportErrorCode("token_too_large")
            if match.start() != previous:
                self.escape = False
            previous = match.end()
            char = match[0]
            if self.string:
                if self.escape:
                    self.escape = False
                elif char == b"\\":
                    self.escape = True
                elif char == b'"':
                    self.string = False
                    self.length = 0
            else:
                self.length = 0
                if char == b'"':
                    self.string = True
                elif char in (b"{", b"["):
                    self.depth += 1
                    if self.depth > MAX_DEPTH:
                        raise ImportErrorCode("too_deep")
                elif char in (b"}", b"]"):
                    self.depth -= 1
        if previous < len(data):
            self.escape = False
        self.length += len(data) - previous
        if self.length > MAX_TOKEN:
            raise ImportErrorCode("token_too_large")
        return data


def objects(source: BinaryIO, *, lines: bool = False) -> Iterator[Raw]:
    """A top-level array or a stream of objects, with one bounded object in memory."""
    depth = 0
    total = 0
    started = False
    finished = False
    seen_keys: list[set[str]] = []
    for event, value in ijson.basic_parse(Guarded(source), multiple_values=lines, use_float=True):
        if not started and not lines:
            if event != "start_array":
                raise ImportErrorCode("invalid_format")
            started = True
            continue
        if depth == 0:
            if event == "end_array" and not lines:
                finished = True
                continue
            if event != "start_map" or finished:
                raise ImportErrorCode("invalid_format")
            builder = ObjectBuilder()
            total = 0
        total += 64 + (len(value.encode("utf8")) if isinstance(value, str) else 0)
        if total > MAX_ENTITY:
            raise ImportErrorCode("entity_too_large")
        if event in ("start_array", "start_map"):
            depth += 1
            if event == "start_map":
                seen_keys.append(set())
        elif event in ("end_array", "end_map"):
            depth -= 1
            if event == "end_map":
                seen_keys.pop()
        elif event == "map_key":
            if value in seen_keys[-1]:
                raise ImportErrorCode("duplicate_key")
            seen_keys[-1].add(value)
        builder.event(event, value)
        if depth == 0:
            yield cast(Raw, builder.value)
    if depth or not lines and not finished:
        raise ImportErrorCode("invalid_format")


def _directory(path: Path) -> None:
    # ZipFile creates a Python object per central directory record. Check size before opening.
    size = path.stat().st_size
    with path.open("rb") as source:
        start = max(0, size - 65557)
        source.seek(start)
        tail = source.read()
        index = tail.rfind(b"PK\x05\x06")
        if index < 0 or index + 22 > len(tail):
            raise ImportErrorCode("invalid_archive")
        count, length, offset, comment = struct.unpack_from("<HIIH", tail, index + 10)
        if index + 22 + comment != len(tail):
            raise ImportErrorCode("invalid_archive")
        end = start + index
        if end >= 20:
            source.seek(end - 20)
            locator = source.read(20)
            if locator.startswith(b"PK\x06\x07"):
                source.seek(struct.unpack_from("<Q", locator, 8)[0])
                extra = source.read(56)
                if len(extra) != 56 or not extra.startswith(b"PK\x06\x06"):
                    raise ImportErrorCode("invalid_archive")
                count, length, offset = struct.unpack_from("<QQQ", extra, 32)
        if count > MAX_ENTRIES or length > 32 * 1024**2 or offset + length > end:
            raise ImportErrorCode("archive_limit")


@contextmanager
def checked_zip(path: Path) -> Iterator[tuple[ZipFile, list[ZipInfo]]]:
    _directory(path)
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES:
            raise ImportErrorCode("archive_limit")
        seen = set()
        total = 0
        for item in entries:
            name = item.orig_filename.replace("\\", "/")
            if (
                name.startswith("/")
                or ":" in name
                or "\x00" in name
                or ".." in PurePosixPath(name).parts
                or name.casefold() in seen
                or stat.S_ISLNK(item.external_attr >> 16)
                or item.flag_bits & 1
                or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            ):
                raise ImportErrorCode("unsafe_archive")
            seen.add(name.casefold())
            total += item.file_size
            if item.file_size > MAX_FILE or total > MAX_EXPANDED:
                raise ImportErrorCode("archive_limit")
        yield archive, entries
