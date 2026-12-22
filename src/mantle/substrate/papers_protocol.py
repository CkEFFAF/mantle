"""Papers, parsed blocks, marks and translations (m33, 0013; migration 0096).

Paper text, figures and anything a bot adds are private to their owner and untrusted. Marks refer
to a block by its stable anchor and keep the quoted text, so they survive a new parse; a quote
that can no longer be found leaves the mark ``orphaned`` instead of deleting it.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

PARSE_PAPER = "paper.parse"
ASSIST_PAPER = "paper.assist"

type ParseStatus = Literal["pending", "parsing", "ready", "failed"]
type ReadingStatus = Literal["unread", "reading", "read"]
type Parser = Literal["latex", "mineru_device", "mineru_cloud", "pdf_layout"]
type BlockKind = Literal[
    "heading", "para", "figure", "table", "equation", "caption", "reference", "footnote", "chrome"
]
type MarkKind = Literal["key", "highlight", "comment"]
type Category = Literal["goal", "contribution", "method", "claim", "observation", "limitation"]
type MarkStatus = Literal["proposed", "accepted", "rejected"]
type AssistTask = Literal["keys", "translate"]
type Stage = Literal["queued", "fetch", "extract", "structure", "save"]

CATEGORIES: tuple[Category, ...] = (
    "goal",
    "contribution",
    "method",
    "claim",
    "observation",
    "limitation",
)
ARTIFACTS = ("figure", "table", "equation")
# A parse that has said nothing for this long lost its worker and may be queued again.
STALE_PARSE = timedelta(minutes=15)
MAX_BLOCKS = 5000
MAX_BLOCK_TEXT = 20_000
MAX_MARKS = 1000
MAX_REPLIES = 100
MAX_MEDIA = 80
MAX_MEDIA_BYTES = 2_000_000
# The figure that shows how a method works says so early in its caption.
PIPELINE = (
    r"pipeline|overview|framework|architecture|workflow|overall|schematic|流程|框架|架构|总体|整体"
)
PIPELINE_WITHIN = 160
_ARXIV = re.compile(r"(?:[0-9]{4}\.[0-9]{4,5}|[a-z][a-z-]{1,15}(?:\.[A-Z]{2})?/[0-9]{7})")


class PaperNotFound(LookupError):
    pass


class PaperConflict(Exception):
    def __init__(self, current: int) -> None:
        super().__init__(current)
        self.current = current


class InvalidPaper(ValueError):
    """The message is a field name, safe to return."""


class PaperExists(Exception):
    """The same arXiv id, DOI or file is already in the owner's papers."""

    def __init__(self, paper_id: UUID) -> None:
        super().__init__("exists")
        self.paper_id = paper_id


def arxiv_id(raw: str) -> str | None:
    """The bare identifier in an arXiv link, ``arXiv:`` reference or id, without its version."""
    text = raw.strip()
    text = re.sub(r"^(?:https?://)?(?:www\.|export\.)?arxiv\.org/", "", text, flags=re.I)
    text = re.sub(r"^arxiv:\s*", "", text, flags=re.I)
    text = re.sub(r"^(?:abs|pdf|html|e-print|src)/", "", text)
    text = re.sub(r"(?:v[0-9]{1,3})?(?:\.pdf)?(?:[?#].*)?/?$", "", text)
    return text if _ARXIV.fullmatch(text) else None


def assisting(paper: "Paper", task: str, now: datetime) -> bool:
    """A bot is at work on this. One that has said nothing for a while lost its worker."""
    state = paper.assist.get(task)
    if not isinstance(state, dict) or state.get("status") != "running":
        return False
    return now - datetime.fromisoformat(str(state["at"])) < STALE_PARSE


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True, slots=True, kw_only=True)
class Paper:
    id: UUID
    title: str
    scope_id: str | None = None
    entry_id: UUID | None = None
    authors: tuple[str, ...] = ()
    venue: str = ""
    year: int | None = None
    arxiv_id: str | None = None
    doi: str | None = None
    source_sha256: str | None = None
    page_count: int | None = None
    parse_status: ParseStatus = "pending"
    parse_stage: Stage = "queued"
    parse_progress: float = 0
    parse_error: str | None = None
    parse_attempts: tuple[JsonObject, ...] = ()
    parser: Parser | None = None
    structure_version: int = 0
    assist: JsonObject = field(default_factory=dict)
    reading_status: ReadingStatus = "unread"
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PaperRow:
    """A queue row: the paper, how far it was read and its mark counts."""

    paper: Paper
    progress: float = 0
    read_at: datetime | None = None
    keys: int = 0
    proposed: int = 0
    comments: int = 0
    # The picture that stands for the paper in a list: its pipeline figure, else its first.
    figure: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Block:
    seq: int
    kind: BlockKind
    anchor: str
    text: str = ""
    section_no: str = ""
    level: int = 0
    latex: str | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    media_id: UUID | None = None
    number: str | None = None
    caption: str = ""
    cells: JsonValue = None
    confidence: float = 1
    source: Parser = "latex"


@dataclass(frozen=True, slots=True, kw_only=True)
class Media:
    id: UUID
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    width: int
    height: int
    data: bytes = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class Parsed:
    """What one parse replaces. Empty metadata leaves the stored value alone."""

    parser: Parser
    blocks: tuple[Block, ...]
    media: tuple[Media, ...] = ()
    title: str = ""
    authors: tuple[str, ...] = ()
    year: int | None = None
    venue: str = ""
    doi: str | None = None
    page_count: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Reply:
    id: UUID
    author: JsonObject
    body: str
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Mark:
    id: UUID
    paper_id: UUID
    anchor: str
    kind: MarkKind
    start: int | None = None
    end: int | None = None
    quote: str = ""
    category: Category | None = None
    summary: str = ""
    body: str = ""
    status: MarkStatus = "accepted"
    created_by: JsonObject = field(default_factory=dict)
    orphaned: bool = False
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None
    replies: tuple[Reply, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class NoteRow:
    """One highlight or comment with its paper, for the notes panel."""

    mark: Mark
    title: str
    section_no: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Hit:
    paper_id: UUID
    title: str
    anchor: str
    section_no: str
    excerpt: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadingState:
    last_anchor: str = ""
    progress: float = 0
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Outline:
    headings: tuple[Block, ...]
    artifacts: tuple[Block, ...]
    blocks: int
    text_chars: int


def cover(blocks: Iterable[Block]) -> UUID | None:
    figures = [b for b in blocks if b.kind == "figure" and b.media_id is not None]
    shown = [b for b in figures if re.search(PIPELINE, b.caption[:PIPELINE_WITHIN], re.I)]
    return next((b.media_id for b in shown + figures), None)


def check_mark(mark: Mark, block: Block) -> Mark:
    """A text mark must quote its block exactly; a mark on a whole block carries no offsets."""
    if mark.kind == "key":
        if mark.category not in CATEGORIES:
            raise InvalidPaper("category")
        if not mark.summary.strip():
            raise InvalidPaper("summary")
    elif mark.category is not None:
        raise InvalidPaper("category")
    if len(mark.summary) > 300:
        raise InvalidPaper("summary")
    if len(mark.body) > 8000 or "\x00" in mark.body + mark.summary:
        raise InvalidPaper("body")
    if (mark.start is None) != (mark.end is None):
        raise InvalidPaper("start")
    if mark.start is None or mark.end is None:
        if mark.kind == "highlight":
            raise InvalidPaper("start")
        return replace(mark, quote=(block.caption or block.text)[:2000])
    if not 0 <= mark.start < mark.end <= len(block.text) or mark.end - mark.start > 2000:
        raise InvalidPaper("start")
    if block.text[mark.start : mark.end] != mark.quote:
        raise InvalidPaper("quote")
    return mark


def relocate(mark: Mark, blocks: dict[str, Block]) -> Mark:
    """Find a mark's quote again after a new parse: same anchor first, then anywhere once."""
    here = blocks.get(mark.anchor)
    if mark.start is None:
        return replace(mark, orphaned=here is None)
    if here is not None:
        at = here.text.find(mark.quote)
        if at >= 0:
            return replace(mark, start=at, end=at + len(mark.quote), orphaned=False)
    found = [(b, b.text.find(mark.quote)) for b in blocks.values() if mark.quote in b.text]
    if len(found) == 1:
        block, at = found[0]
        return replace(
            mark, anchor=block.anchor, start=at, end=at + len(mark.quote), orphaned=False
        )
    return replace(mark, orphaned=True)


def check_blocks(blocks: Iterable[Block]) -> tuple[Block, ...]:
    rows = tuple(blocks)
    if not rows or len(rows) > MAX_BLOCKS or len({b.anchor for b in rows}) != len(rows):
        raise InvalidPaper("blocks")
    if any(len(b.text) > MAX_BLOCK_TEXT or "\x00" in b.text for b in rows):
        raise InvalidPaper("blocks")
    return rows


class PaperStore(Protocol):
    async def papers(
        self,
        ctx: TenantContext,
        *,
        scope_id: str | None = None,
        status: ReadingStatus | None = None,
        query: str = "",
        limit: int = 200,
    ) -> list[PaperRow]: ...

    async def get(self, ctx: TenantContext, paper_id: UUID) -> Paper: ...

    async def add(self, ctx: TenantContext, paper: Paper, now: datetime) -> Paper:
        """Insert and queue the first parse in one transaction."""
        ...

    async def update(
        self, ctx: TenantContext, paper: Paper, now: datetime, *, expected: int
    ) -> Paper:
        """Change title, authors, venue, year, scope and reading status."""
        ...

    async def delete(self, ctx: TenantContext, paper_id: UUID) -> None: ...

    async def requeue(self, ctx: TenantContext, paper_id: UUID, now: datetime, key: UUID) -> Paper:
        """Queue another parse. A parse already waiting or running raises ``PaperConflict``."""
        ...

    async def progress(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        now: datetime,
        *,
        status: ParseStatus,
        stage: Stage,
        fraction: float,
        error: str | None = None,
        attempts: tuple[JsonObject, ...] | None = None,
    ) -> None: ...

    async def finish(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        parsed: Parsed,
        now: datetime,
        *,
        attempts: tuple[JsonObject, ...],
    ) -> Paper:
        """Replace every block and image, drop stale translations and relocate marks."""
        ...

    async def assist(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        task: AssistTask,
        state: JsonObject,
        now: datetime,
        *,
        queue: UUID | None = None,
    ) -> Paper:
        """Record what a bot is doing. ``queue`` starts the work: ``PaperConflict`` if it runs."""
        ...

    async def outline(self, ctx: TenantContext, paper_id: UUID) -> Outline: ...

    async def blocks(
        self, ctx: TenantContext, paper_id: UUID, *, start: int = 0, limit: int = 200
    ) -> list[Block]: ...

    async def find_blocks(
        self, ctx: TenantContext, paper_id: UUID, anchors: tuple[str, ...]
    ) -> list[Block]: ...

    async def media(self, ctx: TenantContext, paper_id: UUID, media_id: UUID) -> Media: ...

    async def search(self, ctx: TenantContext, query: str, *, limit: int = 20) -> list[Hit]: ...

    async def translations(
        self, ctx: TenantContext, paper_id: UUID, lang: str, anchors: tuple[str, ...]
    ) -> dict[str, str]:
        """Only translations of the current text."""
        ...

    async def translated(self, ctx: TenantContext, paper_id: UUID, lang: str) -> tuple[int, int]:
        """(translated, translatable) paragraphs."""
        ...

    async def save_translations(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        lang: str,
        items: dict[str, str],
        author: str,
        now: datetime,
    ) -> int: ...

    async def marks(self, ctx: TenantContext, paper_id: UUID) -> list[Mark]: ...

    async def save_mark(
        self, ctx: TenantContext, mark: Mark, now: datetime, *, expected: int | None = None
    ) -> Mark: ...

    async def get_mark(self, ctx: TenantContext, mark_id: UUID) -> Mark: ...

    async def delete_mark(self, ctx: TenantContext, mark_id: UUID) -> None: ...

    async def add_reply(
        self, ctx: TenantContext, mark_id: UUID, reply: Reply, now: datetime
    ) -> Mark: ...

    async def notes(
        self, ctx: TenantContext, *, scope_id: str | None = None, limit: int = 200
    ) -> list[NoteRow]: ...

    async def reading_state(self, ctx: TenantContext, paper_id: UUID) -> ReadingState: ...

    async def save_reading_state(
        self, ctx: TenantContext, paper_id: UUID, state: ReadingState, now: datetime
    ) -> None: ...

    async def formula_key(self, ctx: TenantContext) -> str | None:
        """The reader's own key for formula recognition, if there is a usable one."""
        ...

    async def save_formula_key(self, ctx: TenantContext, key: str | None, now: datetime) -> None:
        """Keep the key sealed, or forget it."""
        ...
