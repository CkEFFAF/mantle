"""In-memory papers store with the behaviour of migration 0096."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .papers_protocol import (
    ARTIFACTS,
    ASSIST_PAPER,
    MAX_MARKS,
    MAX_REPLIES,
    PARSE_PAPER,
    STALE_PARSE,
    AssistTask,
    Block,
    Hit,
    Mark,
    Media,
    NoteRow,
    Outline,
    Paper,
    PaperConflict,
    PaperExists,
    PaperNotFound,
    PaperRow,
    Parsed,
    ParseStatus,
    ReadingState,
    ReadingStatus,
    Reply,
    Stage,
    assisting,
    check_blocks,
    check_mark,
    cover,
    relocate,
    text_hash,
)

type _Key = tuple[UUID, UUID]


class InMemoryPaperStore:
    def __init__(self) -> None:
        self.scopes: set[tuple[UUID, str]] = set()
        self.jobs: list[tuple[UUID, str, str]] = []
        self._papers: dict[_Key, Paper] = {}
        self._blocks: dict[_Key, tuple[Block, ...]] = {}
        self._media: dict[_Key, dict[UUID, Media]] = {}
        self._text: dict[tuple[UUID, UUID, str, str], tuple[str, str]] = {}
        self._marks: dict[_Key, Mark] = {}
        self._state: dict[_Key, ReadingState] = {}
        self._keys: dict[UUID, str] = {}

    def _of(self, ctx: TenantContext, paper_id: UUID) -> Paper:
        paper = self._papers.get((ctx.user_id, paper_id))
        if paper is None:
            raise PaperNotFound
        return paper

    def _scope(self, ctx: TenantContext, scope_id: str | None) -> None:
        if scope_id is not None and (ctx.user_id, scope_id) not in self.scopes:
            raise PaperNotFound

    def _marks_of(self, owner: UUID, paper_id: UUID) -> list[Mark]:
        return [m for (o, _), m in self._marks.items() if o == owner and m.paper_id == paper_id]

    async def papers(
        self,
        ctx: TenantContext,
        *,
        scope_id: str | None = None,
        status: ReadingStatus | None = None,
        query: str = "",
        limit: int = 200,
    ) -> list[PaperRow]:
        rows = []
        for (owner, key), p in self._papers.items():
            text = " ".join((p.title, *p.authors, p.arxiv_id or "")).lower()
            if (
                owner != ctx.user_id
                or scope_id not in (None, p.scope_id)
                or status not in (None, p.reading_status)
                or query.strip().lower() not in text
            ):
                continue
            state = self._state.get((owner, key), ReadingState())
            marks = self._marks_of(owner, key)
            keys = [m.status for m in marks if m.kind == "key"]
            rows.append(
                PaperRow(
                    paper=p,
                    progress=state.progress,
                    read_at=state.updated_at,
                    keys=keys.count("accepted"),
                    proposed=keys.count("proposed"),
                    comments=sum(m.kind == "comment" for m in marks),
                    figure=cover(self._blocks.get((owner, key), ())),
                )
            )
        order = ("reading", "unread", "read")
        rows.sort(key=lambda r: r.paper.id)
        rows.sort(key=lambda r: r.paper.updated_at or datetime.min, reverse=True)
        rows.sort(key=lambda r: order.index(r.paper.reading_status))
        return rows[:limit]

    async def get(self, ctx: TenantContext, paper_id: UUID) -> Paper:
        return self._of(ctx, paper_id)

    async def add(self, ctx: TenantContext, paper: Paper, now: datetime) -> Paper:
        self._scope(ctx, paper.scope_id)
        for (owner, key), p in self._papers.items():
            if owner == ctx.user_id and any(
                getattr(paper, name) is not None and getattr(paper, name) == getattr(p, name)
                for name in ("arxiv_id", "doi", "source_sha256")
            ):
                raise PaperExists(key)
        saved = replace(paper, created_at=now, updated_at=now, version=1)
        self._papers[ctx.user_id, paper.id] = saved
        self.jobs.append((ctx.user_id, PARSE_PAPER, str(paper.id)))
        return saved

    async def update(
        self, ctx: TenantContext, paper: Paper, now: datetime, *, expected: int
    ) -> Paper:
        self._scope(ctx, paper.scope_id)
        old = self._of(ctx, paper.id)
        if old.version != expected:
            raise PaperConflict(old.version)
        saved = replace(
            old,
            title=paper.title,
            authors=paper.authors,
            venue=paper.venue,
            year=paper.year,
            scope_id=paper.scope_id,
            reading_status=paper.reading_status,
            updated_at=now,
            version=old.version + 1,
        )
        self._papers[ctx.user_id, paper.id] = saved
        return saved

    async def delete(self, ctx: TenantContext, paper_id: UUID) -> None:
        self._of(ctx, paper_id)
        key = (ctx.user_id, paper_id)
        for mark in self._marks_of(*key):
            del self._marks[ctx.user_id, mark.id]
        for table in (self._papers, self._blocks, self._media, self._state):
            table.pop(key, None)
        self._text = {k: v for k, v in self._text.items() if k[:2] != key}

    async def requeue(self, ctx: TenantContext, paper_id: UUID, now: datetime, key: UUID) -> Paper:
        paper = self._of(ctx, paper_id)
        if (
            paper.parse_status in ("pending", "parsing")
            and now - (paper.updated_at or now) < STALE_PARSE
        ):
            raise PaperConflict(paper.version)
        saved = replace(
            paper,
            parse_status="pending",
            parse_stage="queued",
            parse_progress=0,
            parse_error=None,
            updated_at=now,
        )
        self._papers[ctx.user_id, paper_id] = saved
        self.jobs.append((ctx.user_id, PARSE_PAPER, str(paper_id)))
        return saved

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
        paper = self._of(ctx, paper_id)
        if queue is not None:
            if assisting(paper, task, now):
                raise PaperConflict(paper.version)
            self.jobs.append((ctx.user_id, ASSIST_PAPER, str(paper_id)))
        saved = replace(paper, assist={**paper.assist, task: {**state, "at": now.isoformat()}})
        self._papers[ctx.user_id, paper_id] = saved
        return saved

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
    ) -> None:
        paper = self._of(ctx, paper_id)
        self._papers[ctx.user_id, paper_id] = replace(
            paper,
            parse_status=status,
            parse_stage=stage,
            parse_progress=fraction,
            parse_error=error,
            parse_attempts=paper.parse_attempts if attempts is None else attempts,
            updated_at=now,
        )

    async def finish(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        parsed: Parsed,
        now: datetime,
        *,
        attempts: tuple[JsonObject, ...],
    ) -> Paper:
        paper, blocks = self._of(ctx, paper_id), check_blocks(parsed.blocks)
        key = (ctx.user_id, paper_id)
        self._blocks[key] = blocks
        self._media[key] = {m.id: m for m in parsed.media}
        where = {b.anchor: b for b in blocks}
        self._text = {
            k: v
            for k, v in self._text.items()
            if k[:2] != key or (k[3] in where and text_hash(where[k[3]].text) == v[1])
        }
        for mark in self._marks_of(*key):
            self._marks[ctx.user_id, mark.id] = relocate(mark, where)
        saved = replace(
            paper,
            parse_status="ready",
            parse_stage="save",
            parse_progress=1,
            parse_error=None,
            parser=parsed.parser,
            parse_attempts=attempts,
            structure_version=paper.structure_version + 1,
            title=parsed.title[:500] or paper.title,
            authors=parsed.authors or paper.authors,
            year=paper.year if parsed.year is None else parsed.year,
            venue=parsed.venue[:200] or paper.venue,
            page_count=parsed.page_count or paper.page_count,
            updated_at=now,
            version=paper.version + 1,
        )
        self._papers[key] = saved
        return saved

    def _rows(self, ctx: TenantContext, paper_id: UUID) -> tuple[Block, ...]:
        self._of(ctx, paper_id)
        return self._blocks.get((ctx.user_id, paper_id), ())

    async def outline(self, ctx: TenantContext, paper_id: UUID) -> Outline:
        rows = self._rows(ctx, paper_id)
        body = [b for b in rows if b.kind != "chrome"]
        return Outline(
            headings=tuple(b for b in rows if b.kind == "heading"),
            artifacts=tuple(b for b in rows if b.kind in ARTIFACTS),
            blocks=len(body),
            text_chars=sum(len(b.text) for b in body),
        )

    async def blocks(
        self, ctx: TenantContext, paper_id: UUID, *, start: int = 0, limit: int = 200
    ) -> list[Block]:
        return [b for b in self._rows(ctx, paper_id) if b.seq >= start][:limit]

    async def find_blocks(
        self, ctx: TenantContext, paper_id: UUID, anchors: tuple[str, ...]
    ) -> list[Block]:
        return [b for b in self._rows(ctx, paper_id) if b.anchor in anchors]

    async def media(self, ctx: TenantContext, paper_id: UUID, media_id: UUID) -> Media:
        found = self._media.get((ctx.user_id, paper_id), {}).get(media_id)
        if found is None:
            raise PaperNotFound
        return found

    async def search(self, ctx: TenantContext, query: str, *, limit: int = 20) -> list[Hit]:
        q = query.strip().lower()
        hits = []
        for row in await self.papers(ctx) if q else ():
            for b in self._rows(ctx, row.paper.id):
                if b.kind in ("heading", "para", "caption", "figure", "table") and (
                    q in f"{b.text} {b.caption}".lower()
                ):
                    at = max(0, b.text.lower().find(q) - 80)
                    hits.append(
                        Hit(
                            paper_id=row.paper.id,
                            title=row.paper.title,
                            anchor=b.anchor,
                            section_no=b.section_no,
                            excerpt=b.text[at : at + 240],
                        )
                    )
        return hits[:limit]

    async def translations(
        self, ctx: TenantContext, paper_id: UUID, lang: str, anchors: tuple[str, ...]
    ) -> dict[str, str]:
        found = {}
        for b in self._rows(ctx, paper_id):
            row = self._text.get((ctx.user_id, paper_id, lang, b.anchor))
            if b.anchor in anchors and row is not None and row[1] == text_hash(b.text):
                found[b.anchor] = row[0]
        return found

    async def translated(self, ctx: TenantContext, paper_id: UUID, lang: str) -> tuple[int, int]:
        rows = self._rows(ctx, paper_id)
        done = await self.translations(ctx, paper_id, lang, tuple(b.anchor for b in rows))
        return len(done), sum(b.kind == "para" for b in rows)

    async def save_translations(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        lang: str,
        items: dict[str, str],
        author: str,
        now: datetime,
    ) -> int:
        rows = [b for b in self._rows(ctx, paper_id) if b.anchor in items]
        for b in rows:
            self._text[ctx.user_id, paper_id, lang, b.anchor] = (items[b.anchor], text_hash(b.text))
        return len(rows)

    async def marks(self, ctx: TenantContext, paper_id: UUID) -> list[Mark]:
        seq = {b.anchor: b.seq for b in self._rows(ctx, paper_id)}
        rows = [m for m in self._marks_of(ctx.user_id, paper_id) if m.status != "rejected"]
        return sorted(
            rows,
            key=lambda m: (
                seq.get(m.anchor, 10**9),
                -1 if m.start is None else m.start,
                m.created_at or datetime.min,
                m.id,
            ),
        )

    async def save_mark(
        self, ctx: TenantContext, mark: Mark, now: datetime, *, expected: int | None = None
    ) -> Mark:
        key = (ctx.user_id, mark.id)
        if expected is None:
            block = next(
                (b for b in self._rows(ctx, mark.paper_id) if b.anchor == mark.anchor), None
            )
            if block is None:
                raise PaperNotFound
            checked = check_mark(mark, block)
            if key in self._marks or len(self._marks_of(ctx.user_id, mark.paper_id)) >= MAX_MARKS:
                raise PaperConflict(1)
            saved = replace(
                checked, version=1, orphaned=False, replies=(), created_at=now, updated_at=now
            )
        else:
            old = await self.get_mark(ctx, mark.id)
            if old.version != expected:
                raise PaperConflict(old.version)
            saved = replace(
                old,
                category=mark.category,
                summary=mark.summary,
                body=mark.body,
                status=mark.status,
                updated_at=now,
                version=old.version + 1,
            )
        self._marks[key] = saved
        return saved

    async def get_mark(self, ctx: TenantContext, mark_id: UUID) -> Mark:
        mark = self._marks.get((ctx.user_id, mark_id))
        if mark is None:
            raise PaperNotFound
        return mark

    async def delete_mark(self, ctx: TenantContext, mark_id: UUID) -> None:
        await self.get_mark(ctx, mark_id)
        del self._marks[ctx.user_id, mark_id]

    async def add_reply(
        self, ctx: TenantContext, mark_id: UUID, reply: Reply, now: datetime
    ) -> Mark:
        mark = await self.get_mark(ctx, mark_id)
        if mark.kind != "comment":
            raise PaperNotFound
        if len(mark.replies) >= MAX_REPLIES:
            raise PaperConflict(mark.version)
        saved = replace(mark, replies=(*mark.replies, replace(reply, created_at=now)))
        self._marks[ctx.user_id, mark_id] = saved
        return saved

    async def notes(
        self, ctx: TenantContext, *, scope_id: str | None = None, limit: int = 200
    ) -> list[NoteRow]:
        rows = []
        for (owner, _), mark in self._marks.items():
            if owner != ctx.user_id or mark.kind == "key":
                continue
            paper = self._papers[owner, mark.paper_id]
            if scope_id not in (None, paper.scope_id):
                continue
            block = next(
                (b for b in self._rows(ctx, mark.paper_id) if b.anchor == mark.anchor), None
            )
            rows.append(
                NoteRow(mark=mark, title=paper.title, section_no=block.section_no if block else "")
            )
        rows.sort(key=lambda r: r.mark.id)
        rows.sort(key=lambda r: r.mark.updated_at or datetime.min, reverse=True)
        return rows[:limit]

    async def reading_state(self, ctx: TenantContext, paper_id: UUID) -> ReadingState:
        self._of(ctx, paper_id)
        return self._state.get((ctx.user_id, paper_id), ReadingState())

    async def save_reading_state(
        self, ctx: TenantContext, paper_id: UUID, state: ReadingState, now: datetime
    ) -> None:
        paper = self._of(ctx, paper_id)
        self._state[ctx.user_id, paper_id] = replace(state, updated_at=now)
        if paper.reading_status == "unread":
            self._papers[ctx.user_id, paper_id] = replace(
                paper, reading_status="reading", version=paper.version + 1
            )

    async def formula_key(self, ctx: TenantContext) -> str | None:
        return self._keys.get(ctx.user_id)

    async def save_formula_key(self, ctx: TenantContext, key: str | None, now: datetime) -> None:
        if key is None:
            self._keys.pop(ctx.user_id, None)
        else:
            self._keys[ctx.user_id] = key
