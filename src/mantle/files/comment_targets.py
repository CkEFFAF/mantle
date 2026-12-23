"""Load the authorized revision and verify selections against its visible content."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID

from pycrdt import Text, XmlFragment
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from mantle.core.protocol import JsonObject
from mantle.substrate.library_protocol import (
    Comment,
    Conflict,
    Document,
    Invalid,
    Item,
    LibraryUnit,
    Missing,
    QuotaExceeded,
)

from .anchors import Match, TextAnchor, relocate
from .device import DeviceFileService, Digest, FilePath, Version, validate_path
from .documents import Documents, Snapshot, _export, _load, _merge, merged
from .relative import resolve, rich_text, runs, visible
from .service import Library, _live

_TEXT_ANCHOR = TypeAdapter(TextAnchor)
MAX_TEXT = 1024 * 1024
type DeviceAccess = Callable[[UUID, str, bool], Awaitable[DeviceFileService]]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class LibraryTarget(Strict):
    library_item: UUID
    version: UUID | None = None


class DeviceTarget(Strict):
    device_id: UUID
    path: FilePath
    content_hash: Digest | None = None
    version: Version | None = None


class DocumentTarget(Strict):
    document_id: UUID


type CommentTarget = LibraryTarget | DeviceTarget | DocumentTarget
TARGET = TypeAdapter(CommentTarget)


def identity(target: CommentTarget) -> str:
    if isinstance(target, DeviceTarget):
        return f"device:{target.device_id}:{sha256(target.path.encode()).hexdigest()}"
    if isinstance(target, DocumentTarget):
        return f"document:{target.document_id}"
    return f"library:{target.library_item}"


class TextSelection(Strict):
    kind: Literal["text"]
    quote: str = Field(min_length=1, max_length=2048)
    start: int = Field(ge=0, le=MAX_TEXT)
    page: int = Field(default=0, ge=0, le=15)


type Position = Annotated[
    str, StringConstraints(min_length=4, max_length=32, pattern=r"^[A-Za-z0-9+/]+={0,2}$")
]


class YSelection(Strict):
    kind: Literal["yjs"]
    quote: str = Field(min_length=1, max_length=2048)
    start: int = Field(ge=0, le=MAX_TEXT)
    seq: int = Field(ge=0, le=2**53 - 1)
    start_rel: Position
    end_rel: Position


class PdfSelection(Strict):
    kind: Literal["pdf"]
    page: int = Field(ge=1, le=100000)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def inside(self) -> Self:
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("Outside the selected page")
        return self


class CellSelection(Strict):
    kind: Literal["cells"]
    sheet: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
    row: int = Field(ge=1, le=1048576)
    column: int = Field(ge=1, le=16384)
    end_row: int = Field(ge=1, le=1048576)
    end_column: int = Field(ge=1, le=16384)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.row > self.end_row or self.column > self.end_column:
            raise ValueError("Invalid cell range")
        return self


class ImageSelection(Strict):
    """A rectangle of a picture, as parts of its width and height."""

    kind: Literal["image"]
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def inside(self) -> Self:
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("Outside the picture")
        return self


class ExcerptSelection(Strict):
    """Words of a Word or PowerPoint file as the reader sees them. The server cannot check
    them against the file, so an excerpt never carries a replacement it could apply."""

    kind: Literal["excerpt"]
    quote: str = Field(min_length=1, max_length=2048, pattern=r"^[^\x00]+$")
    nth: int = Field(default=0, ge=0, le=100000)
    slide: int | None = Field(default=None, ge=1, le=100000)


type Selection = Annotated[
    TextSelection | YSelection | PdfSelection | CellSelection | ImageSelection | ExcerptSelection,
    Field(discriminator="kind"),
]


def _edit(row: Document, match: Match, replacement: str) -> tuple[bytes, tuple[bytes, bytes]]:
    doc = _load(merged(row))
    before = doc.get_state()
    text = visible(row)
    expected = text[: match.start] + replacement + text[match.end :]
    start, end = match.start, match.end
    if row.format == "markdown":
        body = doc.get("body", type=Text)
        if not isinstance(body, Text):
            raise Invalid
        left, right = len(text[:start].encode()), len(text[:end].encode())
        del body[left:right]
        if replacement:
            body.insert(left, replacement)
    else:
        root = doc.get("body", type=XmlFragment)
        if not isinstance(root, XmlFragment) or "\n" in replacement or "\r" in replacement:
            raise Invalid
        for node in runs(root):
            run = rich_text(node)
            if start >= len(run):
                start -= len(run) + 1
                end -= len(run) + 1
                continue
            if start < 0 or end > len(run):
                raise Conflict
            # Keep the marks of the first selected character without emitting markup.
            pos = 0
            marks = None
            for part, attrs in node.diff():
                pos += len(part)
                if pos > start:
                    marks = attrs
                    break
            left, right = len(run[:start].encode()), len(run[:end].encode())
            del node[left:right]
            if replacement:
                node.insert(left, replacement, marks)
            break
        else:
            raise Conflict
    delta = doc.get_update(before)
    change = _merge(row, delta)
    if not change or visible(replace(row, ydoc_state=change[0], pending=())) != expected:
        raise Conflict
    return delta, change


@dataclass(frozen=True, slots=True)
class Source:
    target: CommentTarget
    item: Item | None
    document: Document | None
    text: str | None
    bom: bool = False
    kind: str = "yjs"

    @property
    def key(self) -> str:
        return identity(self.target)

    @property
    def revision(self) -> str:
        if isinstance(self.target, DeviceTarget):
            return str(self.target.content_hash)
        if self.document:
            return str(self.document.seq)
        assert isinstance(self.target, LibraryTarget)
        return str(self.target.version)

    async def check(self, tx: LibraryUnit) -> None:
        if self.item:
            item = await _live(tx, self.item.id)
            if item.version != self.item.version:
                raise Conflict
            if self.document and (await tx.document(item.id)).seq != self.document.seq:
                raise Conflict

    def capture(self, selection: Selection) -> JsonObject:
        if self.kind != selection.kind:
            raise Invalid
        if isinstance(selection, (PdfSelection, CellSelection, ImageSelection, ExcerptSelection)):
            return selection.model_dump(mode="json", exclude_none=True)
        start = selection.start
        text = self.text
        if text is None:
            raise Invalid
        if isinstance(selection, YSelection):
            if not self.document or self.document.seq != selection.seq:
                raise Conflict
            if not resolve(
                self.document,
                text,
                selection.quote,
                start,
                selection.start_rel,
                selection.end_rel,
                capture=True,
            ):
                raise Conflict
        elif selection.page:
            prefix = (b"\xef\xbb\xbf" if self.bom else b"") + text.encode()
            offset = selection.page * 65536
            while offset < len(prefix) and prefix[offset] & 192 == 128:
                offset += 1
            start += len(prefix[:offset].decode("utf-8-sig"))
        end = start + len(selection.quote)
        if text[start:end] != selection.quote:
            raise Conflict
        anchor = selection.model_dump(mode="json", exclude={"page"})
        anchor.update(asdict(TextAnchor.capture(text, start, end)))
        if isinstance(selection, TextSelection):
            anchor["unique"] = text.find(selection.quote) == text.rfind(selection.quote)
        return anchor

    def locate(self, row: Comment) -> Match | None:
        if row.target_key != self.key:
            raise Missing
        if row.anchor.get("kind") != self.kind:
            return None
        if row.anchor.get("kind") in ("pdf", "cells", "image", "excerpt"):
            original = TARGET.validate_python(row.target)
            if isinstance(original, DeviceTarget) and isinstance(self.target, DeviceTarget):
                return Match(0, 0, 0) if original.content_hash == self.target.content_hash else None
            return Match(0, 0, 0) if original == self.target else None
        if self.text is None:
            return None
        anchor = _TEXT_ANCHOR.validate_python(row.anchor)
        if self.document:
            if self.revision == row.anchor.get("revision"):
                return Match(anchor.start, anchor.end, 0)
            return resolve(
                self.document,
                self.text,
                anchor.quote,
                anchor.start,
                str(row.anchor["start_rel"]),
                str(row.anchor["end_rel"]),
                capture=False,
            )
        return relocate(anchor, self.text)


def _decode(raw: bytes) -> tuple[str, bool]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Invalid from None
    if "\x00" in text:
        raise Invalid
    return text, raw.startswith(b"\xef\xbb\xbf")


def _kind(name: str, head: bytes) -> str:
    ext = name.rsplit(".", 1)[-1].lower()
    pdf = b"%PDF-" in head[:1024]
    zipfile = head.startswith(b"PK\x03\x04")
    if ext == "pdf" or pdf:
        return "pdf" if pdf and ext == "pdf" else "unsupported"
    if ext in {"docx", "docm", "pptx", "pptm"}:
        return "excerpt" if zipfile else "unsupported"
    if ext in {"png", "jpg", "jpeg", "bmp", "gif", "avif", "webp"}:
        return "image" if head else "unsupported"
    if ext in {"xlsx", "xlsm"} or zipfile:
        return "cells" if zipfile and ext in {"xlsx", "xlsm"} else "unsupported"
    if ext in {"csv", "tsv"}:
        return "cells" if b"\x00" not in head else "unsupported"
    if ext == "ipynb":
        return "excerpt"
    if ext in {"xls", "doc", "ppt"}:
        return "unsupported"
    return "text"


class Sources:
    def __init__(self, lib: Library, access: DeviceAccess | None = None) -> None:
        self.lib = lib
        self.access = access

    async def load(self, target: CommentTarget, *, text: bool, probe: bool = False) -> Source:
        if isinstance(target, DocumentTarget):
            entry, doc = await Documents(self.lib).get(target.document_id)
            return Source(
                target, entry, doc, await asyncio.to_thread(visible, doc) if text else None
            )
        data = None
        head = b""
        item = None
        if isinstance(target, DeviceTarget):
            if not self.access:
                raise Missing
            validate_path(target.path)
            service = await self.access(target.device_id, target.path, False)
            stat = await service.stat(target.path, True)
            if stat.kind != "file" or not stat.content_hash:
                raise Missing
            if (target.version and stat.version != target.version) or (
                target.content_hash and stat.content_hash != target.content_hash
            ):
                raise Conflict
            target = target.model_copy(
                update={"content_hash": stat.content_hash, "version": stat.version}
            )
            name = target.path
            if probe and not text and stat.size:
                head, _, _ = await service.read(target.path, 0, min(1024, stat.size), stat.version)
            if text:
                if stat.size > MAX_TEXT:
                    raise QuotaExceeded
                data, size, _ = await service.read(target.path, 0, max(1, stat.size), stat.version)
                if size != stat.size or sha256(data).hexdigest() != stat.content_hash:
                    raise Conflict
        else:
            item, blob = await self.lib.content(target.library_item, target.version)
            if item.provenance.get("ref") == f"document:{item.id}":
                raise Conflict
            target = target.model_copy(
                update={"version": target.version or item.current_version_id}
            )
            name = item.name
            if probe and not text and blob.size:
                head = b"".join(
                    [part async for part in await self.lib.stream(blob, 0, min(1024, blob.size))]
                )
            if text:
                if blob.size > MAX_TEXT:
                    raise QuotaExceeded
                data = b"".join([part async for part in await self.lib.stream(blob, 0, blob.size)])
                if sha256(data).hexdigest() != blob.sha256:
                    raise Conflict
        kind = _kind(name, data[:1024] if data is not None else head)
        body, bom = _decode(data) if data is not None and kind == "text" else (None, False)
        return Source(target, item, None, body, bom, kind)

    async def plan(self, source: Source, match: Match, replacement: str) -> "Replacement":
        if source.text is None or match.distance or match.end <= match.start:
            raise Conflict
        if source.document:
            delta, change = await asyncio.to_thread(_edit, source.document, match, replacement)
            raw = await asyncio.to_thread(_export, change[0], source.document.format)
            return Replacement(await Documents(self.lib).stage(raw), delta, change)
        updated = source.text[: match.start] + replacement + source.text[match.end :]
        data = updated.encode("utf-8-sig" if source.bom else "utf8")
        if len(data) > MAX_TEXT:
            raise QuotaExceeded
        if isinstance(source.target, DeviceTarget):
            return Replacement(sha256(data).hexdigest(), device_bytes=data)
        if (
            not isinstance(source.target, LibraryTarget)
            or not source.item
            or source.item.current_version_id != source.target.version
        ):
            raise Conflict
        return Replacement(await Documents(self.lib).stage(data))

    async def commit(self, tx: LibraryUnit, source: Source, plan: "Replacement") -> None:
        item = source.item
        if not item:
            raise Missing
        if source.document and plan.delta and plan.change:
            documents = Documents(self.lib)
            row = await documents.append_update(tx, source.document, plan.delta, plan.change)
            await documents.publish_in(tx, Snapshot(item, row, row.format, plan.digest))
            return
        blob = await tx.blob(plan.digest)
        if not blob:
            raise Conflict
        now = self.lib.clock.now()
        if not blob.refcount and await self.lib.full(tx, (await tx.usage(now))[0] + blob.size):
            raise QuotaExceeded
        await self.lib._revision(
            tx, replace(item, version=item.version + 1, updated_at=now), blob, "comment.accepted"
        )


@dataclass(frozen=True, slots=True)
class Replacement:
    digest: str
    delta: bytes | None = None
    change: tuple[bytes, bytes] | None = None
    device_bytes: bytes | None = None
