"""Owner-scoped Yjs journal and immutable snapshots in the existing library."""

import asyncio
import hashlib
import json
import os
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast
from uuid import UUID

from pycrdt import Doc, Text, XmlElement, XmlFragment, XmlText, get_update, merge_updates

from mantle.core.trust import origin
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.jobs_protocol import JobDraft
from mantle.substrate.library_protocol import (
    COMPACT,
    GC,
    SNAPSHOT,
    Blob,
    Conflict,
    Document,
    DocumentFormat,
    Invalid,
    Item,
    LibraryUnit,
    QuotaExceeded,
    StorageUnavailable,
)
from mantle.substrate.protocol import Owner, UnitOfWork

from .objects import Prepared, object_key, sniff
from .service import DAY, Library, _live, filename

MAX_STATE = 384 * 1024
MAX_JOURNAL = 2 * 1024 * 1024
EMPTY = b"\x00\x00"


@dataclass(frozen=True, slots=True)
class Snapshot:
    item: Item
    document: Document | None
    kind: DocumentFormat
    digest: str | None
    state: bytes = EMPTY  # What a new document starts with.
    vector: bytes = b"\x00"


def _load(state: bytes) -> Doc[Text | XmlFragment]:
    doc: Doc[Text | XmlFragment] = Doc()
    doc.apply_update(state)
    if set(doc.keys()) - {"body"}:
        raise Invalid
    return doc


def merged(row: Document) -> bytes:
    # Serializing only what Doc can display loses causally pending inserts on restart.
    return merge_updates(row.ydoc_state, *row.pending) if row.pending else row.ydoc_state


def _settled(state: bytes) -> bytes:
    """The same document without the text that was deleted from it. ``merge_updates`` only joins
    updates, so every rewrite would leave the former text behind for good. An update that still
    waits for another one is returned as it came: Doc would drop the part it cannot place."""
    doc = _load(state)
    # A difference starts with the number of clients that have something the document lacks.
    return state if get_update(state, doc.get_state())[0] else doc.get_update()


def document_text(row: Document) -> str:
    """The Markdown as it is now, saved as a version or not."""
    return _export(merged(row), "markdown").decode()


def _merge(row: Document, delta: bytes) -> tuple[bytes, bytes] | None:
    if not 2 <= len(delta) <= MAX_STATE:
        raise Invalid
    try:
        before = merged(row)
        after = merge_updates(before, delta)
        if after == before:
            return None
        if len(after) > MAX_STATE:
            after = _settled(after)
        if len(after) > MAX_STATE:
            raise QuotaExceeded
        # A deletion can change the update even when the vector stays identical.
        doc = _load(after)
        if row.format == "richtext":
            _visible_tree(doc.get("body", type=XmlFragment))
        vector = doc.get_state()
        if len(vector) > MAX_STATE:
            raise QuotaExceeded
        return after, vector
    except QuotaExceeded:
        raise
    except Exception:
        raise Invalid from None


def _started(text: str) -> tuple[bytes, bytes]:
    doc = Doc({"body": Text(text)})
    state = doc.get_update()
    if len(state) > MAX_STATE:
        raise QuotaExceeded
    return state, doc.get_state()


def _rewrite(row: Document, text: str) -> tuple[bytes, tuple[bytes, bytes]] | None:
    """An update that turns the text into ``text`` and leaves what both have in common alone, so
    comments and other people's edits elsewhere keep their place."""
    if row.format != "markdown":
        raise Invalid
    doc = _load(merged(row))
    body = cast(Text, doc.get("body", type=Text))
    old, start, end = str(body), 0, 0
    room = min(len(old), len(text))
    while start < room and old[start] == text[start]:
        start += 1
    while end < room - start and old[-1 - end] == text[-1 - end]:
        end += 1
    before = doc.get_state()
    # The shared text counts UTF-8 bytes.
    at, cut = len(old[:start].encode()), len(old[start : len(old) - end].encode())
    with doc.transaction():
        if cut:
            del body[at : at + cut]
        if new := text[start : len(text) - end]:
            body.insert(at, new)
    delta = doc.get_update(before)
    change = _merge(row, delta)
    return (delta, change) if change else None


def difference(row: Document, state: bytes) -> bytes:
    if not state or len(state) > MAX_STATE:
        raise Invalid
    try:
        return get_update(merged(row), state)
    except Exception:
        raise Invalid from None


def _visible_tree(node: Text | XmlFragment | XmlElement, depth: int = 0) -> dict[str, object]:
    """Project the current Y.XmlFragment onto the editor's ProseMirror schema."""
    if isinstance(node, Text) or depth > 64:
        raise Invalid
    content: list[dict[str, object]] = []
    tag = node.tag if isinstance(node, XmlElement) else "doc"
    result: dict[str, object] = {"type": tag, "content": content}
    if isinstance(node, XmlElement) and tag == "heading":
        level = node.attributes.get("level")
        if level is None:
            level = 1
        if isinstance(level, bool) or level not in (1, 2, 3, 4, 5, 6):
            raise Invalid
        result["attrs"] = {"level": int(level)}
    # y-prosemirror drops invalid children or a whole marked text run. Never
    # expose those hidden bytes by flattening or sanitizing an invalid subtree.
    blocks = {"paragraph", "heading", "blockquote", "code_block", "horizontal_rule"}
    allowed = (
        blocks
        if tag in {"doc", "blockquote"}
        else ({"hard_break"} if tag in {"heading", "paragraph"} else set())
    )
    for child in node.children:
        if isinstance(child, XmlElement):
            if child.tag not in allowed:
                raise Invalid
            content.append(_visible_tree(child, depth + 1))
        elif isinstance(child, XmlText) and tag in {"heading", "paragraph", "code_block"}:
            for text, attrs in child.diff():
                if not isinstance(text, str) or not text or (attrs and tag == "code_block"):
                    raise Invalid
                if set(attrs or {}) - {"em", "strong", "code"}:
                    raise Invalid
                part: dict[str, object] = {"type": "text", "text": text}
                marks = [
                    {"type": mark} for mark in ("em", "strong", "code") if mark in (attrs or {})
                ]
                if marks:
                    part["marks"] = marks
                content.append(part)
        else:
            raise Invalid
    if tag == "blockquote" and not content:
        raise Invalid
    return result


def _export(state: bytes, kind: DocumentFormat) -> bytes:
    doc = _load(state)
    if kind == "markdown":
        return str(doc.get("body", type=Text)).encode()
    # Never publish CRDT structs. They can contain deleted text and unrendered edits.
    body = _visible_tree(doc.get("body", type=XmlFragment))
    return json.dumps(
        {"format": "mantle.richtext.v1", "body": body},
        ensure_ascii=False,
    ).encode()


def _write(root: Path, data: bytes) -> Path:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=root, delete=False) as output:
        path = Path(output.name)
        try:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
            return path
        except BaseException:
            output.close()
            path.unlink(missing_ok=True)
            raise


class Documents:
    def __init__(self, lib: Library) -> None:
        self.lib = lib

    async def list(
        self, scope: str, after: UUID | None, limit: int
    ) -> list[tuple[Item, DocumentFormat]]:
        if not 1 <= limit <= 1001:
            raise Invalid
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            await tx.scope(scope)
            return await tx.documents(scope, after, limit)

    async def get(self, key: UUID) -> tuple[Item, Document]:
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            return await _live(tx, key), await tx.document(key)

    async def update(self, key: UUID, delta: bytes) -> tuple[Document, bool]:
        lib = self.lib
        async with lib.store.transaction(lib.ctx, write=True) as tx:
            await _live(tx, key)
            old = await tx.document(key)
            change = await asyncio.to_thread(_merge, old, delta)
            if not change:
                return old, False
            return await self.append_update(tx, old, delta, change), True

    async def append_update(
        self, tx: LibraryUnit, old: Document, delta: bytes, change: tuple[bytes, bytes]
    ) -> Document:
        """Append under the same owner lock as an optional comment acceptance."""
        lib = self.lib
        key = old.id
        data, vector = change
        now = lib.clock.now()
        seq = old.seq + 1
        row = replace(
            old, seq=seq, updated_at=now, pending=(*old.pending, delta), state_vector=vector
        )
        if not old.pending:
            await tx.enqueue(
                JobDraft(
                    "background",
                    COMPACT,
                    now + timedelta(minutes=5),
                    f"{COMPACT}:{lib.user}:{key}:{seq}",
                    lib.user,
                    {"item": str(key), "start": str(seq)},
                ),
                now,
            )
        joined = len(old.ydoc_state) + sum(map(len, row.pending))
        # Past MAX_STATE the merge has dropped deleted text: store that, not the journal.
        if len(row.pending) >= 200 or joined >= MAX_JOURNAL or joined > MAX_STATE:
            row = replace(row, compacted=seq, ydoc_state=data, pending=())
        await tx.save_document(row, delta, None)
        return row

    async def compact(self, key: UUID, start: int) -> None:
        lib = self.lib
        async with lib.store.transaction(lib.ctx, write=True) as tx:
            # Only the internal compactor can operate on a soft-deleted journal.
            row = await tx.document(key, include_trashed=True)
            if not row.pending or row.compacted >= start:
                return
            data = await asyncio.to_thread(merged, row)
            await tx.save_document(
                replace(row, compacted=row.seq, ydoc_state=data, pending=()), None, None
            )

    async def close(self, key: UUID) -> None:
        try:
            await self.publish(await self.prepare(key))
        except (StorageUnavailable, QuotaExceeded, Conflict):
            # No socket remains to retry. Keep one durable job per unsaved revision.
            lib = self.lib
            async with lib.store.transaction(lib.ctx, write=True) as tx:
                await _live(tx, key)
                row = await tx.document(key)
                if row.seq <= row.snapshot_seq:
                    return
                now = lib.clock.now()
                await tx.enqueue(
                    JobDraft(
                        "background",
                        SNAPSHOT,
                        now + timedelta(seconds=30),
                        f"{SNAPSHOT}:{lib.user}:{key}:{row.seq}",
                        lib.user,
                        {"item": str(key), "seq": str(row.seq)},
                    ),
                    now,
                )

    async def retry_snapshot(self, key: UUID, seq: int) -> None:
        _, row = await self.get(key)
        if row.snapshot_seq < seq:
            await self.publish(await self.prepare(key))

    async def stage(self, data: bytes) -> str:
        lib = self.lib
        digest = hashlib.sha256(data).hexdigest()
        media = sniff(data[:8192])
        # Reserve with zero references before external I/O, just like library uploads.
        async with lib.store.transaction(lib.ctx, write=True) as tx:
            blob = await tx.blob(digest)
            if blob and blob.refcount:
                return digest
            now = lib.clock.now()
            if await lib.full(tx, (await tx.usage(now))[0] + len(data)):
                raise QuotaExceeded
            await tx.reserve(
                Blob(digest, len(data), media, object_key(lib.user, digest), 0, now), now
            )
            await lib._schedule(tx, GC, now + DAY)
        try:
            path = await asyncio.to_thread(_write, lib.staging.root, data)
            try:
                await lib.objects.put(lib.user, Prepared(path, digest, media, len(data)))
            finally:
                path.unlink(missing_ok=True)
        except OSError:
            raise StorageUnavailable from None
        return digest

    async def create(self, scope: str, name: str, kind: DocumentFormat, text: str = "") -> Snapshot:
        lib = self.lib
        if kind not in ("markdown", "richtext") or (text and kind != "markdown"):
            raise Invalid
        state, vector = await asyncio.to_thread(_started, text) if text else (EMPTY, b"\x00")
        async with lib.store.transaction(lib.ctx) as tx:
            await tx.scope(scope)
        now = lib.clock.now()
        key = lib.ids()
        suffix = ".md" if kind == "markdown" else ".json"
        title = filename(name)
        row = Item(
            id=key,
            scope_id=scope,
            parent_id=None,
            name=filename(title if title.lower().endswith(suffix) else title + suffix),
            kind="file",
            created_at=now,
            updated_at=now,
            provenance=origin("file", f"document:{key}"),
        )
        digest = await self.stage(_export(state, kind))
        return Snapshot(row, None, kind, digest, state, vector)

    async def write(
        self, key: UUID, seq: int, text: str, digest: str, work: UnitOfWork | None = None
    ) -> tuple[Item, Document]:
        """Replace the text of revision ``seq``; ``digest`` is the staged new content."""
        lib = self.lib
        async with lib.store.transaction(lib.ctx, write=True, work=work) as tx:
            item, old = await _live(tx, key), await tx.document(key)
            if old.seq != seq:
                raise Conflict
            made = await asyncio.to_thread(_rewrite, old, text)
            if made is None:
                return item, old
            row = await self.append_update(tx, old, *made)
            return await self.publish_in(tx, Snapshot(item, row, "markdown", digest))

    async def prepare(self, key: UUID) -> Snapshot:
        item, doc = await self.get(key)
        digest = None
        if doc.snapshot_seq < doc.seq:
            state = await asyncio.to_thread(merged, doc)
            digest = await self.stage(await asyncio.to_thread(_export, state, doc.format))
        return Snapshot(item, doc, doc.format, digest)

    async def publish(
        self, plan: Snapshot, work: UnitOfWork | None = None
    ) -> tuple[Item, Document]:
        lib = self.lib
        async with lib.store.transaction(lib.ctx, write=True, work=work) as tx:
            return await self.publish_in(tx, plan)

    async def publish_in(self, tx: LibraryUnit, plan: Snapshot) -> tuple[Item, Document]:
        lib = self.lib
        item = plan.item
        await tx.scope(item.scope_id)
        doc = plan.document
        seq = 0
        now = lib.clock.now()
        if doc:
            item = await _live(tx, item.id)
            seq = doc.seq
            doc = await tx.document(item.id)
            if doc.snapshot_seq >= seq:
                return item, doc
            if item.current_version_id != doc.snapshot_version_id:
                raise Conflict
            item = replace(item, version=item.version + 1, updated_at=now)
        if not plan.digest:
            raise Conflict
        blob = await tx.blob(plan.digest)
        if not blob:
            raise Conflict
        if not blob.refcount and await lib.full(tx, (await tx.usage(now))[0] + blob.size):
            raise QuotaExceeded
        item = await lib._revision(tx, item, blob, "document.snapshot")
        revision = item.current_version_id
        assert revision is not None
        row = (
            replace(doc, snapshot_version_id=revision, snapshot_seq=seq)
            if doc
            else Document(
                id=item.id,
                format=plan.kind,
                snapshot_version_id=revision,
                updated_at=now,
                ydoc_state=plan.state,
                state_vector=plan.vector,
            )
        )
        await self._commit(tx, item, row)
        return item, row

    async def _commit(self, tx: LibraryUnit, item: Item, row: Document) -> None:
        user = self.lib.user
        event = EventDraft(
            Owner.user(user),
            EventActor("user", user, self.lib.via),
            "document.snapshot",
            {
                "document_id": str(row.id),
                "version_id": str(row.snapshot_version_id),
                "seq": row.snapshot_seq,
            },
            scope_id=item.scope_id,
            trust="untrusted",
            provenance=item.provenance,
        )
        await tx.save_document(row, None, event)
