"""L-12: publish only the exact reviewed, private-data-free snapshot."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import ContentStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict
from mantle.substrate.learning_sites_protocol import Site, SiteStore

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


async def build_manifest(content: ContentStore, ctx: TenantContext, book_id: UUID) -> JsonObject:
    book = await content.get_book(ctx, book_id)
    if book.status == "archived":
        raise InvalidLearning("archived")
    chapters: list[JsonValue] = []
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
        chapters.append({"title": _plain(chapter.title), "sections": sections})
    if not chapters:
        raise InvalidLearning("final_chapters")
    return {"title": _plain(book.title), "desc": _plain(book.desc), "chapters": chapters}


@dataclass(frozen=True, slots=True)
class Preview:
    manifest: JsonObject
    digest: str
    previous: str
    count: int


async def preview(
    content: ContentStore, sites: SiteStore, ctx: TenantContext, book_id: UUID
) -> Preview:
    manifest = await build_manifest(content, ctx, book_id)
    count, previous = await sites.publication(ctx, book_id)
    data = json.dumps(
        [str(book_id), previous, count, manifest],
        sort_keys=True,
        separators=(",", ":"),
    )
    return Preview(manifest, hashlib.sha256(data.encode()).hexdigest(), previous, count)


async def publish(
    content: ContentStore,
    sites: SiteStore,
    ctx: TenantContext,
    book_id: UUID,
    site_id: UUID,
    slug_id: UUID,
    now: datetime,
    preview_digest: str,
) -> Site:
    reviewed = await preview(content, sites, ctx, book_id)
    if reviewed.digest != preview_digest:
        raise LearningConflict(1)
    return await sites.publish(
        ctx,
        Site(site_id, book_id, slug_id.hex, reviewed.manifest, now),
        expected_slug=reviewed.previous,
        expected_count=reviewed.count,
    )
