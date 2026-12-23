"""Learning annotations, edit suggestions and additions (m31 §2.6, §4.7; L-06).

Annotations are private to their owner. Edits wait as suggestions until kept; keeping replaces
the block and keeps its original so it can be reverted. Rows of other accounts raise
``LearningNotFound``.
"""

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from difflib import SequenceMatcher
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .learning_content_protocol import MAX_BLOCK_BYTES, MAX_BLOCKS, Note, Section
from .learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

type MarkKind = Literal["highlight", "comment", "ink", "pin"]
type EditState = Literal["pending", "kept", "reverted", "dismissed"]
type AdditionState = Literal["draft", "body", "note"]
CHANGE_LIMIT = 50


def _plain(text: str, prior: str, limit: int) -> str:
    # This editor is not a knowledge-linking capability. Retain exact, existing
    # links in the same sentence only. No new node references may be introduced.
    links = re.findall(r"\[\[[^\]]*\]\]", text)
    if (
        not text.strip()
        or len(text) > limit
        or "\x00" in text
        or text.count("[[") != len(links)
        or any(link not in prior for link in links)
    ):
        raise InvalidLearning("edited")
    return text


def _paragraph(key: UUID, text: str, previous: JsonValue = None) -> JsonObject:
    """Retain unchanged sentences, including their citations, across insertions."""
    lines = text.split("\n")
    if not 1 <= len(lines) <= 8:
        raise InvalidLearning("edited")
    old = [s for s in previous if isinstance(s, dict)] if isinstance(previous, list) else []
    before = [str(s.get("text", "")) for s in old]
    if lines == before:
        raise InvalidLearning("edited")
    result: list[JsonValue] = []
    for tag, i, end, j, stop in SequenceMatcher(None, before, lines).get_opcodes():
        if tag == "equal":
            result.extend(old[i:end])
            continue
        for n in range(j, stop):
            original = old[i + n - j] if i + n - j < end else {}
            sentence = _plain(lines[n], str(original.get("text", "")), 300)
            # The injected change id and line number give new lines a stable
            # sid. An existing sid survives a rewrite. Never nest citations
            # without bound when the same sentence is edited repeatedly.
            sid = original.get("sid") or f"s_{key.hex[-15:]}{n}"
            cite: JsonObject = {"kind": "unsourced"}
            if previous is not None:
                prior = original.get("cite")
                if isinstance(prior, dict) and prior.get("kind") == "edited":
                    prior = prior.get("orig_cite")
                cite = {"kind": "edited", "edit_id": str(key), "orig_cite": prior}
            result.append({"sid": sid, "text": sentence, "cite": cite})
    return {"t": "p", "s": result}


def revised(section: Section, blocks: list[JsonObject]) -> Section:
    """An old read or approval must never attest to a new body."""
    ids = [
        sentence.get("sid")
        for block in blocks
        if isinstance(lines := block.get("s"), list)
        for sentence in lines
        if isinstance(sentence, dict)
    ]
    if (
        len(ids) != len(set(ids))
        or len(blocks) > MAX_BLOCKS
        or (len(json.dumps(blocks, ensure_ascii=False).encode()) > MAX_BLOCK_BYTES)
    ):
        raise InvalidLearning("blocks")
    return replace(section, blocks=tuple(blocks), review="pending", feedback="", read_at=None)


@dataclass(frozen=True, slots=True)
class Annotation:
    id: UUID
    book_id: UUID
    anchor: JsonObject
    kind: MarkKind
    color: str = "yellow"
    body: str = ""
    ink: tuple[JsonObject, ...] = ()
    replies: tuple[JsonObject, ...] = ()
    section_revision: int = 1
    orphaned: bool = False
    version: int = 1
    created_at: datetime | None = None

    def section_id(self) -> UUID:
        value = self.anchor.get("section_id")
        if not isinstance(value, str):
            raise LearningNotFound
        try:
            return UUID(value)
        except ValueError:
            raise LearningNotFound from None


@dataclass(frozen=True, slots=True)
class Edit:
    id: UUID
    section_id: UUID
    block_idx: int
    original: JsonObject
    """The block as it was, so keeping can be reverted."""
    edited: str
    source: str = "user"
    instruction: str | None = None
    reason: str = ""
    auto: bool = False
    state: EditState = "pending"
    decided_at: datetime | None = None
    created_at: datetime | None = None
    section_revision: int | None = None

    def replacement(self) -> JsonObject:
        kind = self.original.get("t")
        if kind == "p":
            return _paragraph(self.id, self.edited, self.original.get("s"))
        if kind == "list":
            lines = self.edited.split("\n")
            old = self.original.get("items")
            if not isinstance(old, list) or not 2 <= len(lines) <= 8 or lines == old:
                raise InvalidLearning("edited")
            items: list[JsonValue] = [
                _plain(line, str(old[i]) if i < len(old) else "", 200)
                for i, line in enumerate(lines)
            ]
            return {"t": "list", "items": items}
        if kind in ("sum", "note", "ans30"):
            before = str(self.original.get("text", ""))
            if before == self.edited:
                raise InvalidLearning("edited")
            limit = {"sum": 120, "note": 200, "ans30": 300}[str(kind)]
            return {"t": kind, "text": _plain(self.edited, before, limit)}
        raise InvalidLearning("block_idx")

    def apply(self, section: Section, state: EditState) -> Section:
        if (
            self.section_revision != section.revision
            or not 0 <= self.block_idx < len(section.blocks)
            or (self.state, state) not in (("pending", "kept"), ("kept", "reverted"))
        ):
            raise LearningConflict(section.revision)
        blocks = list(section.blocks)
        before, after = self.original, self.replacement()
        if state == "reverted":
            before, after = after, before
        if blocks[self.block_idx] != before:
            raise LearningConflict(section.revision)
        blocks[self.block_idx] = after
        return revised(section, blocks)


@dataclass(frozen=True, slots=True)
class Addition:
    id: UUID
    section_id: UUID
    after_block_idx: int
    text: str
    state: AdditionState = "draft"
    created_at: datetime | None = None
    extra: JsonObject = field(default_factory=dict)
    section_revision: int | None = None
    note_id: UUID | None = None

    def apply(self, section: Section) -> Section:
        if self.section_revision != section.revision or not -1 <= self.after_block_idx < len(
            section.blocks
        ):
            raise LearningConflict(section.revision)
        blocks = list(section.blocks)
        blocks.insert(self.after_block_idx + 1, _paragraph(self.id, self.text))
        return revised(section, blocks)


@dataclass(frozen=True, slots=True)
class SectionChanges:
    section_id: UUID
    section_revision: int
    edits: tuple[Edit, ...]
    additions: tuple[Addition, ...]


def review_edit(
    section: Section,
    final: bool,
    request: Edit,
    current: Edit | None,
    now: datetime,
    expected_revision: int | None,
) -> tuple[Edit, Section | None]:
    """Compare immutable fields and transition only a live, locked suggestion."""
    if expected_revision is not None and section.revision != expected_revision:
        raise LearningConflict(section.revision)
    if request.state == "pending":
        if current is not None or final or request.decided_at is not None:
            raise LearningConflict(section.revision)
        draft = replace(
            request,
            section_revision=request.section_revision
            if request.section_revision is not None
            else section.revision,
            created_at=now,
        )
        draft.apply(section, "kept")
        return draft, None
    if not current or current.section_id != section.id:
        raise LearningNotFound
    if replace(request, state=current.state, decided_at=current.decided_at) != current:
        raise LearningConflict(section.revision)
    saved = replace(current, state=request.state, decided_at=now)
    if request.state == "dismissed" and current.state == "pending":
        return saved, None
    if final:
        raise LearningConflict(section.revision)
    updated = current.apply(section, request.state)
    return replace(saved, section_revision=section.revision + 1), updated


def draft_addition(section: Section, item: Addition, now: datetime) -> Addition:
    if (
        item.state != "draft"
        or item.note_id is not None
        or item.section_revision not in (None, section.revision)
    ):
        raise LearningConflict(section.revision)
    if (
        not -1 <= item.after_block_idx < len(section.blocks)
        or not item.text.strip()
        or len(item.text) > 2000
    ):
        raise InvalidLearning("addition")
    return replace(item, section_revision=section.revision, created_at=now)


def filed_addition(
    section: Section,
    final: bool,
    item: Addition,
    expected_revision: int,
    space_id: UUID,
    note_id: UUID | None,
) -> tuple[Addition, Note | Section]:
    if item.section_id != section.id:
        raise LearningNotFound
    if expected_revision != section.revision or item.state != "draft":
        raise LearningConflict(section.revision)
    if note_id is not None:
        note = Note(note_id, space_id, "阅读补充 · " + section.title, item.text, "reading", False)
        return replace(item, state="note", note_id=note_id), note
    if final:
        raise LearningConflict(section.revision)
    return replace(item, state="body", section_revision=section.revision + 1), item.apply(section)


class MarkStore(Protocol):
    async def annotations(self, ctx: TenantContext, book_id: UUID) -> list[Annotation]: ...

    async def save_annotation(
        self, ctx: TenantContext, item: Annotation, now: datetime, *, expected: int | None = None
    ) -> Annotation: ...

    async def delete_annotation(
        self, ctx: TenantContext, annotation_id: UUID, *, expected: int | None = None
    ) -> None: ...

    async def edits(self, ctx: TenantContext, section_id: UUID) -> list[Edit]: ...

    async def get_edit(self, ctx: TenantContext, edit_id: UUID) -> Edit: ...

    async def save_edit(
        self, ctx: TenantContext, item: Edit, now: datetime, *, expected_revision: int | None = None
    ) -> Edit:
        """Insert a suggestion, or transition the saved immutable one alongside its revision."""
        ...

    async def additions(self, ctx: TenantContext, section_id: UUID) -> list[Addition]: ...

    async def save_addition(
        self, ctx: TenantContext, item: Addition, now: datetime
    ) -> Addition: ...

    async def file_addition(
        self,
        ctx: TenantContext,
        section_id: UUID,
        addition_id: UUID,
        now: datetime,
        *,
        expected_revision: int,
        note_id: UUID | None,
    ) -> Addition:
        """File once. A supplied note id selects a private note, otherwise change the body."""
        ...

    async def changes(self, ctx: TenantContext, chapter_id: UUID) -> list[SectionChanges]: ...

    async def delete_addition(self, ctx: TenantContext, addition_id: UUID) -> None: ...
