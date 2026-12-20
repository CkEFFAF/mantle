"""Public sites (m31 §4.14; L-12): a read-only snapshot of a book's finalized chapters.

Only final chapters go out; sentences without a source are left out by default; terms become
plain text (node ids stay private); nothing from notes, annotations or the knowledge web is
included. Publishing again replaces the snapshot and the slug.
"""

import re
import secrets
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import ContentStore
from mantle.substrate.learning_protocol import InvalidLearning
from mantle.substrate.learning_sites_protocol import Site, SiteStore

_TERM = re.compile(r"\[\[[0-9a-fA-F-]{36}\|([^\]]{1,40})\]\]")


def _plain(text: str) -> str:
    return _TERM.sub(r"\1", text)


def _public_block(raw: JsonObject, keep_unsourced: bool) -> JsonObject | None:
    block: Any = raw
    kind = block.get("t")
    if kind == "p":
        sentences = []
        for s in block.get("s") or []:
            cite = s.get("cite") or {}
            if cite.get("kind") == "unsourced" and not keep_unsourced:
                continue
            out: JsonObject = {"text": _plain(str(s.get("text", "")))}
            if cite.get("kind") == "calc":
                out["note"] = "示意数值"
            sentences.append(out)
        return {"t": "p", "s": list[JsonValue](sentences)} if sentences else None
    if kind in ("sum", "note", "ans30"):
        return {"t": kind, "text": _plain(str(block.get("text", "")))}
    if kind == "list":
        return {"t": "list", "items": [_plain(str(i)) for i in block.get("items") or []]}
    if kind in ("flow", "cmp"):
        return dict(block)
    return None  # figures and boards stay private for now


async def build_manifest(
    content: ContentStore, ctx: TenantContext, book_id: UUID, *, keep_unsourced: bool = False
) -> JsonObject:
    book = await content.get_book(ctx, book_id)
    chapters: list[JsonValue] = []
    for chapter in await content.chapters(ctx, book_id):
        if chapter.status != "final":
            continue
        sections: list[JsonValue] = []
        for section in await content.sections(ctx, chapter.id):
            blocks = [
                b
                for b in (_public_block(x, keep_unsourced) for x in section.blocks)
                if b is not None
            ]
            sections.append({"title": section.title, "blocks": list[JsonValue](blocks)})
        chapters.append({"title": chapter.title, "sections": sections})
    if not chapters:
        raise InvalidLearning("final_chapters")
    return {"title": book.title, "desc": book.desc, "chapters": chapters}


async def publish(
    content: ContentStore,
    sites: SiteStore,
    ctx: TenantContext,
    book_id: UUID,
    site_id: UUID,
    now: datetime,
    *,
    keep_unsourced: bool = False,
) -> Site:
    manifest = await build_manifest(content, ctx, book_id, keep_unsourced=keep_unsourced)
    return await sites.publish(ctx, Site(site_id, book_id, secrets.token_hex(8), manifest, now))
