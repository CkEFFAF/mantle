"""Annotations, edit suggestions and additions (m31 §4.7; L-06).

Only a user's decision may advance a draft. The store compares the reviewed
revision and applies the decision with the new body or private note atomically.
"""

import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import ContentStore, Section
from mantle.substrate.learning_marks_protocol import Addition, Annotation, Edit, MarkKind, MarkStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

# A bot answers at more length than a margin note.
MAX_ANSWER = 4000
INSTRUCTIONS = ("plain", "short", "example", "fix", "comments")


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

    async def _annotation(
        self, ctx: TenantContext, book_id: UUID, annotation_id: UUID
    ) -> Annotation:
        rows = await self.store.annotations(ctx, book_id)
        found = next((a for a in rows if a.id == annotation_id), None)
        if found is None:
            raise LearningNotFound
        return found

    async def rewrite_comment(
        self, ctx: TenantContext, book_id: UUID, annotation_id: UUID, body: str, expected: int
    ) -> Annotation:
        """Change the words of a comment. Its passage and its replies stay."""
        if not body.strip() or len(body) > 2000 or "\x00" in body:
            raise InvalidLearning("body")
        found = await self._annotation(ctx, book_id, annotation_id)
        if found.kind != "comment":
            raise InvalidLearning("kind")
        return await self.store.save_annotation(
            ctx, replace(found, body=body.strip()), self._now(), expected=expected
        )

    async def reply(
        self,
        ctx: TenantContext,
        book_id: UUID,
        annotation_id: UUID,
        text: str,
        expected: int,
        *,
        bot: tuple[UUID, str] | None = None,
    ) -> Annotation:
        """Add a reply. ``bot`` is the verified id and name whose answer the user files here."""
        if not text.strip() or len(text) > (MAX_ANSWER if bot else 1000):
            raise InvalidLearning("text")
        found = await self._annotation(ctx, book_id, annotation_id)
        if len(found.replies) >= 50:
            raise InvalidLearning("replies")
        reply: JsonObject = {"who": "me", "text": text, "at": self._now().isoformat()}
        if bot is not None:
            reply |= {"who": f"bot:{bot[0]}", "name": bot[1]}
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
        expected_revision: int | None = None,
        expected_version: int | None = None,
        source: str = "user",
        instruction: str | None = None,
        reason: str = "",
        auto: bool = False,
    ) -> Edit:
        section = await self.content.get_section(ctx, section_id)
        if expected_version is not None and section.version != expected_version:
            raise LearningConflict(section.version)
        if expected_revision is not None and section.revision != expected_revision:
            raise LearningConflict(section.revision)
        if type(block_idx) is not int or not 0 <= block_idx < len(section.blocks):
            raise InvalidLearning("block_idx")
        if (
            not edited.strip()
            or len(edited) > 4000
            or len(reason) > 300
            or "\x00" in edited + reason + source
            or len(source) > 80
            or (source != "user" and not (source.startswith("agent:") and source[6:].strip()))
        ):
            raise InvalidLearning("edited")
        if (
            instruction is not None
            and instruction not in INSTRUCTIONS
            and not (
                instruction.startswith("custom:")
                and instruction[7:].strip()
                and len(instruction) <= 207
                and "\x00" not in instruction
            )
        ):
            raise InvalidLearning("instruction")
        edit = Edit(
            self._ids(),
            section_id,
            block_idx,
            dict(section.blocks[block_idx]),
            edited.strip(),
            source,
            instruction,
            reason,
            auto,
            section_revision=section.revision,
        )
        # Check that the entire proposal fits, without touching the original.
        edit.apply(section, "kept")
        return await self.store.save_edit(ctx, edit, self._now())

    async def decide(
        self,
        ctx: TenantContext,
        edit_id: UUID,
        action: Literal["keep", "revert", "dismiss"],
        *,
        expected_revision: int,
    ) -> Edit:
        edit = await self.store.get_edit(ctx, edit_id)
        if action not in ("keep", "revert", "dismiss"):
            raise InvalidLearning("action")
        if edit.state != ("kept" if action == "revert" else "pending"):
            raise LearningConflict(1)
        if action != "dismiss" and edit.section_revision != expected_revision:
            raise LearningConflict(expected_revision)
        now = self._now()
        saved = await self.store.save_edit(
            ctx,
            replace(
                edit,
                state="kept"
                if action == "keep"
                else "dismissed"
                if action == "dismiss"
                else "reverted",
                decided_at=now,
            ),
            now,
            expected_revision=expected_revision,
        )
        if action == "keep" and edit.source != "user":
            await self._drop_candidates(ctx, edit)
        return saved

    async def _drop_candidates(self, ctx: TenantContext, kept: Edit) -> None:
        """The other versions offered for the same text can no longer be kept."""
        for other in await self.store.edits(ctx, kept.section_id):
            if other.state == "pending" and (
                other.source,
                other.block_idx,
                other.section_revision,
            ) == (kept.source, kept.block_idx, kept.section_revision):
                with suppress(LearningConflict, LearningNotFound):
                    await self.store.save_edit(
                        ctx, replace(other, state="dismissed", decided_at=self._now()), self._now()
                    )

    async def add(
        self,
        ctx: TenantContext,
        section_id: UUID,
        after_block_idx: int,
        text: str,
        *,
        expected_revision: int,
    ) -> Addition:
        section = await self.content.get_section(ctx, section_id)
        if section.revision != expected_revision:
            raise LearningConflict(section.revision)
        if (
            type(after_block_idx) is not int
            or not -1 <= after_block_idx < len(section.blocks)
            or not text.strip()
            or len(text) > 2000
            or "\x00" in text
            or "[[" in text
        ):
            raise InvalidLearning("addition")
        return await self.store.save_addition(
            ctx,
            Addition(
                self._ids(),
                section_id,
                after_block_idx,
                text.strip(),
                section_revision=section.revision,
            ),
            self._now(),
        )

    async def file(
        self,
        ctx: TenantContext,
        section_id: UUID,
        addition_id: UUID,
        state: Literal["body", "note"],
        *,
        expected_revision: int,
    ) -> Addition:
        if state not in ("body", "note"):
            raise InvalidLearning("state")
        return await self.store.file_addition(
            ctx,
            section_id,
            addition_id,
            self._now(),
            expected_revision=expected_revision,
            note_id=self._ids() if state == "note" else None,
        )
