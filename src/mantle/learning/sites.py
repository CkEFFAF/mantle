"""L-12: publish only the exact reviewed, private-data-free snapshot."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import Book, ContentStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningStore
from mantle.substrate.learning_sites_protocol import Site, SiteStore

type MapMode = Literal["none", "partial", "all"]
MANIFEST_LIMIT = 1_000_000
"""Just under the 1 MiB the table accepts (0064)."""


@dataclass(frozen=True, slots=True)
class Extras:
    """What the owner chose to add to the chapters. Nothing extra is public by default."""

    notes: bool = False
    map: MapMode = "none"


_TERM = re.compile(r"\[\[[^\[\]\|]+\|([^\[\]]*)\]\]")


def _plain(text: str) -> str:
    return _TERM.sub(r"\1", text)


def _public_block(raw: JsonObject) -> JsonObject | None:
    """Whitelist the shape, including nested fields. Never copy a private block verbatim."""
    block: Any = raw
    kind = block["t"]
    if kind == "p":
        sentences: list[JsonValue] = []
        for s in block["s"]:
            cite = s.get("cite") or {}
            # No public citation URL or per-supplement consent is stored yet.
            if cite.get("kind") not in ("link", "chapter", "calc", "visual"):
                continue
            out: JsonObject = {"text": _plain(s["text"])}
            if cite.get("kind") == "calc":
                out["note"] = "示意数值"
            sentences.append(out)
        return {"t": "p", "s": sentences} if sentences else None
    if kind in ("sum", "note", "ans30"):
        return {"t": kind, "text": _plain(block["text"])}
    if kind == "step":
        return {"t": "step", "text": _plain(block["text"])}
    if kind == "table":
        return {
            "t": "table",
            "title": _plain(block["title"]),
            "head": [_plain(cell) for cell in block["head"]],
            "rows": [[_plain(cell) for cell in row] for row in block["rows"]],
        }
    if kind == "code":
        return {"t": "code", "title": _plain(block["title"]), "text": block["text"]}
    if kind == "list":
        return {"t": "list", "items": [_plain(i) for i in block["items"]]}
    if kind == "flow":
        return {
            "t": "flow",
            "title": _plain(block["title"]),
            "steps": [[_plain(head), _plain(detail)] for head, detail in block["steps"]],
        }
    if kind == "cmp":
        result: JsonObject = {
            "t": "cmp",
            "title": _plain(block["title"]),
            "start": _plain(block["start"]),
        }
        for side in ("a", "b"):
            data = block[side]
            result[side] = {
                "h": _plain(data["h"]),
                "steps": [_plain(i) for i in data["steps"]],
                "end": _plain(data["end"]),
            }
        return result
    return None


async def _public_notes(
    content: ContentStore, ctx: TenantContext, space_id: UUID
) -> list[JsonValue]:
    """Only notes the owner marked public, as plain text."""
    return [
        {"title": _plain(note.title), "body": _plain(note.body)}
        for note in await content.notes(ctx, space_id)
        if note.public
    ]


async def _public_map(
    web: LearningStore, ctx: TenantContext, book: Book, covered: set[UUID], mode: MapMode
) -> JsonObject | None:
    """Labels, senses and confirmed links. No ids, notes, reasons, evidence or mastery."""
    members = {m.node_id for m in await web.memberships(ctx, book.space_id) if m.state == "joined"}
    wanted = members if mode == "all" else members & covered
    if not wanted:
        return None
    nodes = sorted(
        await web.nodes(ctx, ids=tuple(sorted(wanted))), key=lambda n: (n.label, n.sense, n.id)
    )
    place = {node.id: i for i, node in enumerate(nodes)}
    links = sorted(
        (place[link.src], place[link.dst], link.type)
        for link in await web.links(ctx, node_ids=tuple(place))
        if link.verified
        and link.status == "accepted"
        and link.type != "undecided"
        and link.src in place
        and link.dst in place
    )
    return {
        "nodes": [{"label": _plain(n.label), "sense": _plain(n.sense)} for n in nodes],
        "links": [{"src": src, "dst": dst, "type": kind} for src, dst, kind in links],
    }


async def build_manifest(
    content: ContentStore,
    ctx: TenantContext,
    book_id: UUID,
    extras: Extras = Extras(),
    web: LearningStore | None = None,
) -> JsonObject:
    book = await content.get_book(ctx, book_id)
    if book.status == "archived":
        raise InvalidLearning("archived")
    chapters: list[JsonValue] = []
    covered: set[UUID] = set()
    for chapter in await content.chapters(ctx, book_id):
        if chapter.status != "final":
            continue
        parts = await content.sections(ctx, chapter.id)
        snapshot = (chapter.finalized_snapshot or {}).get("sections")
        if not parts or not isinstance(snapshot, list) or len(snapshot) != len(parts):
            raise LearningConflict(chapter.version)
        sections: list[JsonValue] = []
        for section, ref in zip(parts, snapshot, strict=True):
            if (
                not isinstance(ref, dict)
                or ref.get("id") != str(section.id)
                or ref.get("revision") != section.revision
            ):
                raise LearningConflict(chapter.version)
            blocks = [_public_block(x) for x in section.blocks]
            sections.append(
                {"title": _plain(section.title), "blocks": [b for b in blocks if b is not None]}
            )
        covered.update(chapter.node_ids)
        chapters.append({"title": _plain(chapter.title), "sections": sections})
    if not chapters:
        raise InvalidLearning("final_chapters")
    manifest: JsonObject = {
        "title": _plain(book.title),
        "desc": _plain(book.desc),
        "chapters": chapters,
    }
    if extras.notes and (notes := await _public_notes(content, ctx, book.space_id)):
        manifest["notes"] = notes
    if extras.map != "none":
        if web is None:
            raise ValueError("A knowledge map needs the learning store")
        if (graph := await _public_map(web, ctx, book, covered, extras.map)) is not None:
            manifest["map"] = graph
    if len(json.dumps(manifest, ensure_ascii=False).encode()) > MANIFEST_LIMIT:
        raise InvalidLearning("size")
    return manifest


@dataclass(frozen=True, slots=True)
class Preview:
    manifest: JsonObject
    digest: str
    previous: str
    count: int


async def preview(
    content: ContentStore,
    sites: SiteStore,
    ctx: TenantContext,
    book_id: UUID,
    extras: Extras = Extras(),
    web: LearningStore | None = None,
) -> Preview:
    manifest = await build_manifest(content, ctx, book_id, extras, web)
    count, previous = await sites.publication(ctx, book_id)
    data = json.dumps(
        [str(book_id), previous, count, manifest],
        sort_keys=True,
        separators=(",", ":"),
    )
    return Preview(manifest, hashlib.sha256(data.encode()).hexdigest(), previous, count)


async def reviewed(
    content: ContentStore,
    sites: SiteStore,
    ctx: TenantContext,
    book_id: UUID,
    preview_digest: str,
    extras: Extras = Extras(),
    web: LearningStore | None = None,
) -> Preview:
    """The content as it is now, only if it is still what the owner saw."""
    current = await preview(content, sites, ctx, book_id, extras, web)
    if not hmac.compare_digest(current.digest, preview_digest):
        raise LearningConflict(1)
    return current


async def publish(
    content: ContentStore,
    sites: SiteStore,
    ctx: TenantContext,
    book_id: UUID,
    site_id: UUID,
    slug_id: UUID,
    now: datetime,
    preview_digest: str,
    extras: Extras = Extras(),
    web: LearningStore | None = None,
) -> Site:
    seen = await reviewed(content, sites, ctx, book_id, preview_digest, extras, web)
    return await sites.publish(
        ctx,
        Site(site_id, book_id, slug_id.hex, seen.manifest, now),
        expected_slug=seen.previous,
        expected_count=seen.count,
    )
