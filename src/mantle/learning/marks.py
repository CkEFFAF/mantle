"""Annotations, edit suggestions and additions (m31 §4.7; L-06).

Suggestions from the user, an agent or the reviewer wait until the user keeps them. Keeping
replaces the block (a paragraph becomes one sentence citing the edit, with the old citation kept
as ``orig_cite``) and stores the original so revert can put it back. An addition is a draft until
the user files it as body text (a new unsourced paragraph, their own words) or as a note.
"""

import re
import secrets
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import ContentStore, Section
from mantle.substrate.learning_marks_protocol import Addition, Annotation, Edit, MarkKind, MarkStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

INSTRUCTIONS = ("plain", "short", "example", "fix", "comments")


def _edited_block(original: JsonObject, text: str, edit_id: UUID) -> JsonObject:
    kind = original.get("t")
    if kind == "p":
        sentences = original.get("s") or []
        first = sentences[0] if isinstance(sentences, list) and sentences else {}
        orig_cite = first.get("cite") if isinstance(first, dict) else None
        return {
            "t": "p",
            "s": [
                {
                    "sid": "s_" + secrets.token_hex(4),
                    "text": text[:300],
                    "cite": {"kind": "edited", "edit_id": str(edit_id), "orig_cite": orig_cite},
                }
            ],
        }
    if kind in ("sum", "note", "ans30"):
        return {"t": kind, "text": text[: {"sum": 120, "note": 200, "ans30": 300}[str(kind)]]}
    if kind == "list":
        items = [line.strip() for line in text.splitlines() if line.strip()][:8]
        if len(items) < 2:
            raise InvalidLearning("edited")
        return {"t": "list", "items": list[JsonValue](items)}
    raise InvalidLearning("block_idx")


def _check_anchor(section: Section, anchor: JsonObject, kind: MarkKind) -> None:
    if anchor.get("chapter_id") != str(section.chapter_id):
        raise InvalidLearning("anchor")
    index = anchor.get("block_idx")
    if type(index) is not int or not 0 <= index < len(section.blocks):
        raise InvalidLearning("anchor")
    block = section.blocks[index]
    if anchor.get("kind") == "visual" or "x" in anchor or "y" in anchor:
        if block.get("t") != "fig" or kind == "highlight":
            raise InvalidLearning("anchor")
        if "x" in anchor or "y" in anchor:
            for key in ("x", "y"):
                value = anchor.get(key)
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (float, int))
                    or not 0 <= value <= 100
                ):
                    raise InvalidLearning("anchor")
        if anchor.get("kind") == "visual":
            step, elements = anchor.get("step"), anchor.get("elements")
            if (
                anchor.get("visual_id") != block.get("visual_id")
                or type(step) is not int
                or not 0 <= step < 12
                or not isinstance(elements, list)
                or len(elements) > 64
                or any(not isinstance(e, str) or len(e) > 120 for e in elements)
            ):
                raise InvalidLearning("anchor")
        return
    if kind in ("ink", "pin"):
        return
    lines = block.get("s")
    quote, offset = anchor.get("quote"), anchor.get("offset", 0)
    if (
        block.get("t") != "p"
        or not isinstance(lines, list)
        or not isinstance(quote, str)
        or not quote.strip()
        or type(offset) is not int
        or offset < 0
    ):
        raise InvalidLearning("anchor")
    for line in lines:
        if isinstance(line, dict) and line.get("sid") == anchor.get("sid"):
            visible = re.sub(
                r"\[\[[0-9a-f-]{36}\|([^\]]+)\]\]", r"\1", str(line.get("text")), flags=re.I
            )
            matches = visible.startswith(quote, offset) if "offset" in anchor else quote in visible
            if matches:
                return
    raise InvalidLearning("anchor")


class Marks:
    def __init__(
        self,
        store: MarkStore,
        content: ContentStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.content, self._ids, self._now = store, content, ids, now

    def now(self) -> datetime:
        return self._now()

    async def annotate(
        self,
        ctx: TenantContext,
        book_id: UUID,
        anchor: JsonObject,
        kind: MarkKind,
        *,
        expected_revision: int,
        color: str = "yellow",
        body: str = "",
        ink: tuple[JsonObject, ...] = (),
    ) -> Annotation:
        section_id = anchor.get("section_id")
        if not isinstance(section_id, str):
            raise InvalidLearning("anchor")
        section = await self.content.get_section(ctx, UUID(section_id))
        chapter = await self.content.get_chapter(ctx, section.chapter_id)
        if chapter.book_id != book_id:
            raise LearningNotFound
        if section.revision != expected_revision:
            raise LearningConflict(section.revision)
        _check_anchor(section, anchor, kind)
        if color not in ("yellow", "green", "wavy") or len(body) > 2000 or len(ink) > 50:
            raise InvalidLearning("annotation")
        return await self.store.save_annotation(
            ctx,
            Annotation(self._ids(), book_id, anchor, kind, color, body, ink, (), section.revision),
            self._now(),
        )

    async def reply(
        self, ctx: TenantContext, book_id: UUID, annotation_id: UUID, text: str, expected: int
    ) -> Annotation:
        if not text.strip() or len(text) > 1000:
            raise InvalidLearning("text")
        found = next(
            (a for a in await self.store.annotations(ctx, book_id) if a.id == annotation_id), None
        )
        if found is None:
            raise LearningNotFound
        if len(found.replies) >= 50:
            raise InvalidLearning("replies")
        reply: JsonObject = {"who": "me", "text": text, "at": self._now().isoformat()}
        return await self.store.save_annotation(
            ctx, replace(found, replies=(*found.replies, reply)), self._now(), expected=expected
        )

    async def suggest(
        self,
        ctx: TenantContext,
        section_id: UUID,
        block_idx: int,
        edited: str,
        *,
        source: str = "user",
        instruction: str | None = None,
        reason: str = "",
        auto: bool = False,
    ) -> Edit:
        section = await self.content.get_section(ctx, section_id)
        if not 0 <= block_idx < len(section.blocks):
            raise InvalidLearning("block_idx")
        if not edited.strip() or len(edited) > 4000 or len(reason) > 300:
            raise InvalidLearning("edited")
        if (
            instruction is not None
            and instruction not in INSTRUCTIONS
            and not (instruction.startswith("custom:") and len(instruction) <= 207)
        ):
            raise InvalidLearning("instruction")
        _edited_block(
            section.blocks[block_idx], edited, UUID(int=0)
        )  # the block kind can be edited
        return await self.store.save_edit(
            ctx,
            Edit(
                self._ids(),
                section_id,
                block_idx,
                dict(section.blocks[block_idx]),
                edited.strip(),
                source[:80],
                instruction,
                reason,
                auto,
            ),
            self._now(),
        )

    async def decide(
        self, ctx: TenantContext, edit_id: UUID, action: Literal["keep", "revert", "dismiss"]
    ) -> Edit:
        edit = await self.store.get_edit(ctx, edit_id)
        section = await self.content.get_section(ctx, edit.section_id)
        chapter = await self.content.get_chapter(ctx, section.chapter_id)
        now = self._now()
        blocks = list(section.blocks)
        if action == "keep":
            if edit.state != "pending":
                raise LearningConflict(1)
            if chapter.status == "final" and edit.source != "user":
                raise LearningConflict(1)
            if edit.block_idx >= len(blocks) or blocks[edit.block_idx] != edit.original:
                raise LearningConflict(section.version)  # the text moved on since the suggestion
            blocks[edit.block_idx] = _edited_block(edit.original, edit.edited, edit.id)
            await self.content.save_section(
                ctx,
                replace(section, blocks=tuple(blocks)),
                now,
                expected=section.version,
                source=f"edit:{edit.id}",
            )
            return await self.store.save_edit(ctx, replace(edit, state="kept", decided_at=now), now)
        if action == "revert":
            if edit.state != "kept":
                raise LearningConflict(1)
            if edit.block_idx < len(blocks):
                blocks[edit.block_idx] = dict(edit.original)
                await self.content.save_section(
                    ctx,
                    replace(section, blocks=tuple(blocks)),
                    now,
                    expected=section.version,
                    source=f"revert:{edit.id}",
                )
            return await self.store.save_edit(
                ctx, replace(edit, state="reverted", decided_at=now), now
            )
        if edit.state != "pending":
            raise LearningConflict(1)
        return await self.store.save_edit(
            ctx, replace(edit, state="dismissed", decided_at=now), now
        )

    async def add(
        self, ctx: TenantContext, section_id: UUID, after_block_idx: int, text: str
    ) -> Addition:
        section = await self.content.get_section(ctx, section_id)
        if (
            not -1 <= after_block_idx < max(1, len(section.blocks))
            or not text.strip()
            or len(text) > 2000
        ):
            raise InvalidLearning("addition")
        return await self.store.save_addition(
            ctx, Addition(self._ids(), section_id, after_block_idx, text.strip()), self._now()
        )

    async def file(
        self,
        ctx: TenantContext,
        section_id: UUID,
        addition_id: UUID,
        state: Literal["body", "note"],
    ) -> Addition:
        found = next(
            (a for a in await self.store.additions(ctx, section_id) if a.id == addition_id), None
        )
        if found is None:
            raise LearningNotFound
        if found.state != "draft":
            raise LearningConflict(1)
        if state == "body":
            section = await self.content.get_section(ctx, section_id)
            blocks = list(section.blocks)
            para: JsonObject = {
                "t": "p",
                "s": [
                    {
                        "sid": "s_" + secrets.token_hex(4),
                        "text": found.text[:300],
                        "cite": {"kind": "unsourced"},
                    }
                ],
            }
            blocks.insert(min(found.after_block_idx + 1, len(blocks)), para)
            if len(blocks) > 64:
                raise InvalidLearning("blocks")
            await self.content.save_section(
                ctx,
                replace(section, blocks=tuple(blocks)),
                self._now(),
                expected=section.version,
                source="user",
            )
        return await self.store.save_addition(ctx, replace(found, state=state), self._now())
