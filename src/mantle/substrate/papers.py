"""PostgreSQL papers store (0096). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .events_protocol import EventActor, EventDraft, EventLog
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .papers_protocol import (
    ASSIST_PAPER,
    MAX_MARKS,
    MAX_REPLIES,
    PARSE_PAPER,
    PIPELINE,
    PIPELINE_WITHIN,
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
    relocate,
    text_hash,
)
from .protocol import Owner
from .registry import tenant_query
from .sealed_json import Unavailable, seal, unseal

_K_GET = "SELECT formula_key FROM public.paper_settings WHERE owner_id=$1"
_K_SET = (
    "INSERT INTO public.paper_settings(owner_kind,owner_id,formula_key,updated_at)"
    " VALUES ('user',$1,$2,$3) ON CONFLICT (owner_id,owner_kind)"
    " DO UPDATE SET formula_key=EXCLUDED.formula_key,updated_at=EXCLUDED.updated_at"
)
_P = (
    "p.id,p.title,p.scope_id,p.entry_id,p.authors,p.venue,p.year,p.arxiv_id,p.doi,p.source_sha256,"
    "p.page_count,p.parse_status,p.parse_stage,p.parse_progress,p.parse_error,p.parse_attempts,"
    "p.parser,p.structure_version,p.assist,p.reading_status,p.version,p.created_at,p.updated_at"
)
_LIST = (
    "SELECT " + _P + ",coalesce(r.progress,0) AS progress,r.updated_at AS read_at,"
    "coalesce(m.keys,0) AS keys,coalesce(m.proposed,0) AS proposed,coalesce(m.comments,0) AS comments,"
    "f.media_id AS figure"
    " FROM public.papers p LEFT JOIN public.paper_reading_state r"
    " ON r.owner_id=p.owner_id AND r.owner_kind=p.owner_kind AND r.paper_id=p.id"
    " LEFT JOIN LATERAL (SELECT"
    " count(*) FILTER (WHERE a.kind='key' AND a.status='accepted') AS keys,"
    " count(*) FILTER (WHERE a.kind='key' AND a.status='proposed') AS proposed,"
    " count(*) FILTER (WHERE a.kind='comment') AS comments"
    " FROM public.paper_annotations a WHERE a.owner_id=p.owner_id AND a.paper_id=p.id) m ON true"
    " LEFT JOIN LATERAL (SELECT b.media_id FROM public.paper_blocks b WHERE b.owner_id=p.owner_id"
    " AND b.paper_id=p.id AND b.kind='figure' AND b.media_id IS NOT NULL"
    " ORDER BY (left(b.caption,$7) ~* $6) DESC,b.seq LIMIT 1) f ON true"
    " WHERE p.owner_id=$1 AND ($2::text IS NULL OR p.scope_id=$2)"
    " AND ($3::text IS NULL OR p.reading_status=$3)"
    " AND ($4='' OR strpos(lower(p.title||' '||p.authors::text||' '||coalesce(p.arxiv_id,'')),"
    " lower($4))>0)"
    " ORDER BY (p.reading_status='reading') DESC,(p.reading_status='unread') DESC,"
    "p.updated_at DESC,p.id LIMIT $5"
)
_GET = "SELECT " + _P + " FROM public.papers p WHERE p.owner_id=$1 AND p.id=$2"
_LOCK = _GET + " FOR UPDATE"
_SCOPE = "SELECT 1 FROM public.scopes WHERE owner_id=$1 AND id=$2 AND status='active'"
_SAME = (
    "SELECT id FROM public.papers WHERE owner_id=$1"
    " AND (arxiv_id=$2 OR doi=$3 OR source_sha256=$4) LIMIT 1"
)
_NEW = (
    "INSERT INTO public.papers AS p(owner_kind,owner_id,id,scope_id,entry_id,title,authors,venue,"
    "year,arxiv_id,doi,source_sha256,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$12) RETURNING " + _P
)
_SET = (
    "UPDATE public.papers AS p SET title=$3,authors=$4,venue=$5,year=$6,scope_id=$7,"
    "reading_status=$8,updated_at=$9,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$10 RETURNING " + _P
)
_VERSION = "SELECT version FROM public.papers WHERE owner_id=$1 AND id=$2"
_DELETE = "DELETE FROM public.papers WHERE owner_id=$1 AND id=$2 RETURNING id"
_REQUEUE = (
    "UPDATE public.papers AS p SET parse_status='pending',parse_stage='queued',parse_progress=0,"
    "parse_error=NULL,updated_at=$3 WHERE owner_id=$1 AND id=$2 RETURNING " + _P
)
_PROGRESS = (
    "UPDATE public.papers AS p SET parse_status=$3,parse_stage=$4,parse_progress=$5,parse_error=$6,"
    "parse_attempts=coalesce($7,parse_attempts),updated_at=$8 WHERE owner_id=$1 AND id=$2 RETURNING "
    + _P
)
_READY = (
    "UPDATE public.papers AS p SET parse_status='ready',parse_stage='save',parse_progress=1,"
    "parse_error=NULL,parser=$3,parse_attempts=$4,structure_version=structure_version+1,"
    "title=CASE WHEN $5='' THEN title ELSE $5 END,"
    "authors=CASE WHEN $6::jsonb='[]'::jsonb THEN authors ELSE $6::jsonb END,"
    "year=coalesce($7,year),venue=CASE WHEN $8='' THEN venue ELSE $8 END,"
    "page_count=coalesce($9,page_count),updated_at=$10,version=version+1"
    " WHERE owner_id=$1 AND id=$2 RETURNING " + _P
)
_ASSIST = (
    "UPDATE public.papers AS p SET assist=p.assist||jsonb_build_object($3::text,$4::jsonb)"
    " WHERE owner_id=$1 AND id=$2 RETURNING " + _P
)
_B = (
    "seq,kind,anchor,text,section_no,level,latex,page,bbox,media_id,number,caption,cells,"
    "confidence,source"
)
_B_CLEAR = "DELETE FROM public.paper_blocks WHERE owner_id=$1 AND paper_id=$2"
_M_CLEAR = "DELETE FROM public.paper_media WHERE owner_id=$1 AND paper_id=$2"
_B_NEW = (
    "INSERT INTO public.paper_blocks(owner_kind,owner_id,paper_id,"
    + _B
    + ") VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17)"
)
_M_NEW = (
    "INSERT INTO public.paper_media(owner_kind,owner_id,id,paper_id,media_type,width,height,data)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7)"
)
_M_GET = (
    "SELECT id,media_type,width,height,data FROM public.paper_media"
    " WHERE owner_id=$1 AND paper_id=$2 AND id=$3"
)
_B_PAGE = (
    "SELECT " + _B + " FROM public.paper_blocks"
    " WHERE owner_id=$1 AND paper_id=$2 AND seq>=$3 ORDER BY seq LIMIT $4"
)
_B_ANCHORS = (
    "SELECT " + _B + " FROM public.paper_blocks"
    " WHERE owner_id=$1 AND paper_id=$2 AND anchor=ANY($3::text[]) ORDER BY seq"
)
_B_OUTLINE = (
    "SELECT " + _B + " FROM public.paper_blocks WHERE owner_id=$1 AND paper_id=$2"
    " AND kind IN ('heading','figure','table','equation') ORDER BY seq"
)
_B_TOTAL = (
    "SELECT count(*) AS blocks,coalesce(sum(char_length(text)),0) AS chars"
    " FROM public.paper_blocks WHERE owner_id=$1 AND paper_id=$2 AND kind<>'chrome'"
)
_SEARCH = (
    "SELECT p.id,p.title,b.anchor,b.section_no,"
    " substr(b.text,greatest(1,strpos(lower(b.text),lower($2))-80),240) AS excerpt"
    " FROM public.papers p JOIN public.paper_blocks b"
    " ON b.owner_id=p.owner_id AND b.owner_kind=p.owner_kind AND b.paper_id=p.id"
    " WHERE p.owner_id=$1 AND b.kind IN ('heading','para','caption','figure','table')"
    " AND strpos(lower(b.text||' '||b.caption),lower($2))>0"
    " ORDER BY p.updated_at DESC,p.id,b.seq LIMIT $3"
)
_T_GET = (
    "SELECT t.anchor,t.text,t.source_hash,b.text AS source FROM public.paper_translations t"
    " JOIN public.paper_blocks b ON b.owner_id=t.owner_id AND b.owner_kind=t.owner_kind"
    " AND b.paper_id=t.paper_id AND b.anchor=t.anchor"
    " WHERE t.owner_id=$1 AND t.paper_id=$2 AND t.lang=$3"
    " AND ($4::text[] IS NULL OR t.anchor=ANY($4::text[]))"
)
_T_TOTAL = (
    "SELECT count(*) FROM public.paper_blocks WHERE owner_id=$1 AND paper_id=$2 AND kind='para'"
)
_T_NEW = (
    "INSERT INTO public.paper_translations(owner_kind,owner_id,paper_id,anchor,lang,text,"
    "source_hash,author,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8)"
    " ON CONFLICT (owner_id,owner_kind,paper_id,lang,anchor) DO UPDATE SET text=excluded.text,"
    "source_hash=excluded.source_hash,author=excluded.author,created_at=excluded.created_at"
)
_T_STALE = (
    "DELETE FROM public.paper_translations t WHERE t.owner_id=$1 AND t.paper_id=$2 AND NOT EXISTS ("
    "SELECT 1 FROM unnest($3::text[],$4::text[]) AS live(anchor,hash)"
    " WHERE live.anchor=t.anchor AND live.hash=t.source_hash)"
)
_A = (
    "a.id,a.paper_id,a.anchor,a.kind,a.start_at,a.end_at,a.quote,a.category,a.summary,a.body,"
    "a.status,a.created_by,a.orphaned,a.version,a.created_at,a.updated_at"
)
_A_LIST = (
    "SELECT " + _A + " FROM public.paper_annotations a LEFT JOIN public.paper_blocks b"
    " ON b.owner_id=a.owner_id AND b.owner_kind=a.owner_kind AND b.paper_id=a.paper_id"
    " AND b.anchor=a.anchor WHERE a.owner_id=$1 AND a.paper_id=$2 AND a.status<>'rejected'"
    " ORDER BY b.seq NULLS LAST,a.start_at NULLS FIRST,a.created_at,a.id"
)
_A_GET = "SELECT " + _A + " FROM public.paper_annotations a WHERE a.owner_id=$1 AND a.id=$2"
_A_LOCK = _A_GET + " FOR UPDATE"
_A_COUNT = "SELECT count(*) FROM public.paper_annotations WHERE owner_id=$1 AND paper_id=$2"
_A_NEW = (
    "INSERT INTO public.paper_annotations AS a(owner_kind,owner_id,id,paper_id,anchor,kind,start_at,"
    "end_at,quote,category,summary,body,status,created_by,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$14) RETURNING " + _A
)
_A_SET = (
    "UPDATE public.paper_annotations AS a SET category=$3,summary=$4,body=$5,status=$6,"
    "updated_at=$7,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _A
)
_A_MOVE = (
    "UPDATE public.paper_annotations SET anchor=$3,start_at=$4,end_at=$5,orphaned=$6"
    " WHERE owner_id=$1 AND id=$2"
)
_A_ALL = "SELECT " + _A + " FROM public.paper_annotations a WHERE a.owner_id=$1 AND a.paper_id=$2"
_A_DEL = "DELETE FROM public.paper_annotations WHERE owner_id=$1 AND id=$2 RETURNING id"
_R_LIST = (
    "SELECT id,annotation_id,author,body,created_at FROM public.paper_comment_replies"
    " WHERE owner_id=$1 AND annotation_id=ANY($2::uuid[]) ORDER BY created_at,id"
)
_R_NEW = (
    "INSERT INTO public.paper_comment_replies(owner_kind,owner_id,id,annotation_id,author,body,"
    "created_at) VALUES ('user',$1,$2,$3,$4,$5,$6)"
)
_NOTES = (
    "SELECT " + _A + ",p.title AS paper_title,coalesce(b.section_no,'') AS section_no"
    " FROM public.paper_annotations a JOIN public.papers p"
    " ON p.owner_id=a.owner_id AND p.owner_kind=a.owner_kind AND p.id=a.paper_id"
    " LEFT JOIN public.paper_blocks b ON b.owner_id=a.owner_id AND b.owner_kind=a.owner_kind"
    " AND b.paper_id=a.paper_id AND b.anchor=a.anchor"
    " WHERE a.owner_id=$1 AND a.kind<>'key' AND ($2::text IS NULL OR p.scope_id=$2)"
    " ORDER BY a.updated_at DESC,a.id LIMIT $3"
)
_S_GET = (
    "SELECT r.last_anchor,r.progress,r.updated_at FROM public.papers p"
    " LEFT JOIN public.paper_reading_state r"
    " ON r.owner_id=p.owner_id AND r.owner_kind=p.owner_kind AND r.paper_id=p.id"
    " WHERE p.owner_id=$1 AND p.id=$2"
)
_S_SET = (
    "INSERT INTO public.paper_reading_state(owner_kind,owner_id,paper_id,last_anchor,progress,"
    "updated_at) VALUES ('user',$1,$2,$3,$4,$5) ON CONFLICT (owner_id,owner_kind,paper_id)"
    " DO UPDATE SET last_anchor=excluded.last_anchor,progress=excluded.progress,"
    "updated_at=excluded.updated_at"
)
_STARTED = (
    "UPDATE public.papers SET reading_status='reading',version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND reading_status='unread'"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _paper(r: asyncpg.Record) -> Paper:
    return Paper(
        id=r["id"],
        title=r["title"],
        scope_id=r["scope_id"],
        entry_id=r["entry_id"],
        authors=tuple(_json(r["authors"])),
        venue=r["venue"],
        year=r["year"],
        arxiv_id=r["arxiv_id"],
        doi=r["doi"],
        source_sha256=r["source_sha256"],
        page_count=r["page_count"],
        parse_status=r["parse_status"],
        parse_stage=r["parse_stage"],
        parse_progress=round(r["parse_progress"], 3),
        parse_error=r["parse_error"],
        parse_attempts=tuple(_json(r["parse_attempts"])),
        parser=r["parser"],
        structure_version=r["structure_version"],
        assist=_json(r["assist"]),
        reading_status=r["reading_status"],
        version=r["version"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def _block(r: asyncpg.Record) -> Block:
    box = _json(r["bbox"])
    return Block(
        seq=r["seq"],
        kind=r["kind"],
        anchor=r["anchor"],
        text=r["text"],
        section_no=r["section_no"],
        level=r["level"],
        latex=r["latex"],
        page=r["page"],
        bbox=(box[0], box[1], box[2], box[3]) if box else None,
        media_id=r["media_id"],
        number=r["number"],
        caption=r["caption"],
        cells=_json(r["cells"]),
        confidence=round(r["confidence"], 3),
        source=r["source"],
    )


def _mark(r: asyncpg.Record, replies: tuple[Reply, ...] = ()) -> Mark:
    return Mark(
        id=r["id"],
        paper_id=r["paper_id"],
        anchor=r["anchor"],
        kind=r["kind"],
        start=r["start_at"],
        end=r["end_at"],
        quote=r["quote"],
        category=r["category"],
        summary=r["summary"],
        body=r["body"],
        status=r["status"],
        created_by=_json(r["created_by"]),
        orphaned=r["orphaned"],
        version=r["version"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        replies=replies,
    )


async def _replies(conn: Connection, owner: UUID, marks: list[UUID]) -> dict[UUID, list[Reply]]:
    found: dict[UUID, list[Reply]] = {}
    for r in await conn.fetch(_R_LIST, owner, marks):
        found.setdefault(r["annotation_id"], []).append(
            Reply(
                id=r["id"],
                author=_json(r["author"]),
                body=r["body"],
                created_at=r["created_at"],
            )
        )
    return found


class PostgresPaperStore:
    def __init__(self, database: Database, events: EventLog) -> None:
        self._db, self._events = database, events
        self._jobs = PostgresJobQueue(database)

    @tenant_query
    async def papers(
        self,
        ctx: TenantContext,
        *,
        scope_id: str | None = None,
        status: ReadingStatus | None = None,
        query: str = "",
        limit: int = 200,
    ) -> list[PaperRow]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _LIST,
                ctx.user_id,
                scope_id,
                status,
                query.strip(),
                limit,
                PIPELINE,
                PIPELINE_WITHIN,
            )
        return [
            PaperRow(
                paper=_paper(r),
                progress=round(r["progress"], 3),
                read_at=r["read_at"],
                keys=r["keys"],
                proposed=r["proposed"],
                comments=r["comments"],
                figure=r["figure"],
            )
            for r in rows
        ]

    @tenant_query
    async def get(self, ctx: TenantContext, paper_id: UUID) -> Paper:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, paper_id)
        if row is None:
            raise PaperNotFound
        return _paper(row)

    @tenant_query
    async def add(self, ctx: TenantContext, paper: Paper, now: datetime) -> Paper:
        same = (ctx.user_id, paper.arxiv_id, paper.doi, paper.source_sha256)
        try:
            async with self._db.unit_of_work(ctx) as unit:
                conn = unit.connection_for(self._db, ctx)
                if paper.scope_id is not None and not await conn.fetchval(
                    _SCOPE, ctx.user_id, paper.scope_id
                ):
                    raise PaperNotFound
                if existing := await conn.fetchval(_SAME, *same):
                    raise PaperExists(existing)
                row = await conn.fetchrow(
                    _NEW,
                    ctx.user_id,
                    paper.id,
                    paper.scope_id,
                    paper.entry_id,
                    paper.title,
                    list(paper.authors),
                    paper.venue,
                    paper.year,
                    paper.arxiv_id,
                    paper.doi,
                    paper.source_sha256,
                    now,
                )
                await self._jobs.enqueue(self._draft(ctx, paper.id, paper.id, now), now, work=unit)
        except asyncpg.UniqueViolationError:
            async with self._db.tenant_transaction(ctx) as conn:
                existing = await conn.fetchval(_SAME, *same)
            if existing is None:
                raise PaperConflict(1) from None
            raise PaperExists(existing) from None
        assert row is not None
        return _paper(row)

    @staticmethod
    def _draft(ctx: TenantContext, paper_id: UUID, key: UUID, now: datetime) -> JobDraft:
        return JobDraft(
            "background",
            PARSE_PAPER,
            now,
            f"{PARSE_PAPER}:{paper_id}:{key}",
            ctx.user_id,
            {"paper": str(paper_id)},
            max_attempts=3,
        )

    @tenant_query
    async def update(
        self, ctx: TenantContext, paper: Paper, now: datetime, *, expected: int
    ) -> Paper:
        async with self._db.tenant_transaction(ctx) as conn:
            if paper.scope_id is not None and not await conn.fetchval(
                _SCOPE, ctx.user_id, paper.scope_id
            ):
                raise PaperNotFound
            row = await conn.fetchrow(
                _SET,
                ctx.user_id,
                paper.id,
                paper.title,
                list(paper.authors),
                paper.venue,
                paper.year,
                paper.scope_id,
                paper.reading_status,
                now,
                expected,
            )
            if row is None:
                current = await conn.fetchval(_VERSION, ctx.user_id, paper.id)
                raise PaperNotFound if current is None else PaperConflict(current)
        return _paper(row)

    @tenant_query
    async def delete(self, ctx: TenantContext, paper_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_DELETE, ctx.user_id, paper_id) is None:
                raise PaperNotFound

    @tenant_query
    async def requeue(self, ctx: TenantContext, paper_id: UUID, now: datetime, key: UUID) -> Paper:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_LOCK, ctx.user_id, paper_id)
            if row is None:
                raise PaperNotFound
            if (
                row["parse_status"] in ("pending", "parsing")
                and now - row["updated_at"] < STALE_PARSE
            ):
                raise PaperConflict(row["version"])
            row = await conn.fetchrow(_REQUEUE, ctx.user_id, paper_id, now)
            await self._jobs.enqueue(self._draft(ctx, paper_id, key, now), now, work=unit)
        assert row is not None
        return _paper(row)

    async def _updated(self, conn_unit: Any, ctx: TenantContext, paper: Paper) -> None:
        await self._events.append(
            ctx,
            EventDraft(
                Owner.user(ctx.user_id),
                EventActor("system", None),
                "paper.parse.updated",
                {
                    "id": str(paper.id),
                    "status": paper.parse_status,
                    "stage": paper.parse_stage,
                    "progress": paper.parse_progress,
                },
                scope_id=paper.scope_id,
            ),
            uow=conn_unit,
        )

    @tenant_query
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
        async with self._db.unit_of_work(ctx) as unit:
            row = await unit.connection_for(self._db, ctx).fetchrow(
                _PROGRESS,
                ctx.user_id,
                paper_id,
                status,
                stage,
                fraction,
                error,
                None if attempts is None else [dict(a) for a in attempts],
                now,
            )
            if row is None:
                raise PaperNotFound
            await self._updated(unit, ctx, _paper(row))

    @tenant_query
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
        value = {**state, "at": now.isoformat()}
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_LOCK, ctx.user_id, paper_id)
            if row is None:
                raise PaperNotFound
            if queue is not None:
                if assisting(_paper(row), task, now):
                    raise PaperConflict(row["version"])
                await self._jobs.enqueue(
                    JobDraft(
                        "background",
                        ASSIST_PAPER,
                        now,
                        f"{ASSIST_PAPER}:{paper_id}:{queue}",
                        ctx.user_id,
                        {"paper": str(paper_id), "task": task},
                        max_attempts=2,
                    ),
                    now,
                    work=unit,
                )
            row = await conn.fetchrow(_ASSIST, ctx.user_id, paper_id, task, value)
            assert row is not None
            await self._events.append(
                ctx,
                EventDraft(
                    Owner.user(ctx.user_id),
                    EventActor("system", None),
                    "paper.assist.updated",
                    {"id": str(paper_id), "task": task, "status": str(value["status"])},
                    scope_id=row["scope_id"],
                ),
                uow=unit,
            )
        return _paper(row)

    @tenant_query
    async def finish(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        parsed: Parsed,
        now: datetime,
        *,
        attempts: tuple[JsonObject, ...],
    ) -> Paper:
        blocks, owner = check_blocks(parsed.blocks), ctx.user_id
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            if await conn.fetchrow(_LOCK, owner, paper_id) is None:
                raise PaperNotFound
            await conn.execute(_B_CLEAR, owner, paper_id)
            await conn.execute(_M_CLEAR, owner, paper_id)
            await conn.executemany(
                _M_NEW,
                [
                    (owner, m.id, paper_id, m.media_type, m.width, m.height, m.data)
                    for m in parsed.media
                ],
            )
            await conn.executemany(
                _B_NEW,
                [
                    (
                        owner,
                        paper_id,
                        b.seq,
                        b.kind,
                        b.anchor,
                        b.text,
                        b.section_no,
                        b.level,
                        b.latex,
                        b.page,
                        None if b.bbox is None else list(b.bbox),
                        b.media_id,
                        b.number,
                        b.caption,
                        b.cells,
                        b.confidence,
                        b.source,
                    )
                    for b in blocks
                ],
            )
            await conn.execute(
                _T_STALE,
                owner,
                paper_id,
                [b.anchor for b in blocks],
                [text_hash(b.text) for b in blocks],
            )
            where = {b.anchor: b for b in blocks}
            moved = []
            for r in await conn.fetch(_A_ALL, owner, paper_id):
                old = _mark(r)
                new = relocate(old, where)
                if new != old:
                    moved.append((owner, new.id, new.anchor, new.start, new.end, new.orphaned))
            await conn.executemany(_A_MOVE, moved)
            row = await conn.fetchrow(
                _READY,
                owner,
                paper_id,
                parsed.parser,
                [dict(a) for a in attempts],
                parsed.title[:500],
                list(parsed.authors),
                parsed.year,
                parsed.venue[:200],
                parsed.page_count,
                now,
            )
            assert row is not None
            paper = _paper(row)
            await self._updated(unit, ctx, paper)
        return paper

    @tenant_query
    async def outline(self, ctx: TenantContext, paper_id: UUID) -> Outline:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            rows = [_block(r) for r in await conn.fetch(_B_OUTLINE, ctx.user_id, paper_id)]
            total = await conn.fetchrow(_B_TOTAL, ctx.user_id, paper_id)
        assert total is not None
        return Outline(
            headings=tuple(b for b in rows if b.kind == "heading"),
            artifacts=tuple(b for b in rows if b.kind != "heading"),
            blocks=total["blocks"],
            text_chars=total["chars"],
        )

    @tenant_query
    async def blocks(
        self, ctx: TenantContext, paper_id: UUID, *, start: int = 0, limit: int = 200
    ) -> list[Block]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            return [
                _block(r) for r in await conn.fetch(_B_PAGE, ctx.user_id, paper_id, start, limit)
            ]

    @tenant_query
    async def find_blocks(
        self, ctx: TenantContext, paper_id: UUID, anchors: tuple[str, ...]
    ) -> list[Block]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            rows = await conn.fetch(_B_ANCHORS, ctx.user_id, paper_id, list(anchors))
        return [_block(r) for r in rows]

    @tenant_query
    async def media(self, ctx: TenantContext, paper_id: UUID, media_id: UUID) -> Media:
        async with self._db.tenant_transaction(ctx) as conn:
            r = await conn.fetchrow(_M_GET, ctx.user_id, paper_id, media_id)
        if r is None:
            raise PaperNotFound
        return Media(
            id=r["id"],
            media_type=r["media_type"],
            width=r["width"],
            height=r["height"],
            data=r["data"],
        )

    @tenant_query
    async def search(self, ctx: TenantContext, query: str, *, limit: int = 20) -> list[Hit]:
        if not query.strip():
            return []
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SEARCH, ctx.user_id, query.strip(), limit)
        return [
            Hit(
                paper_id=r["id"],
                title=r["title"],
                anchor=r["anchor"],
                section_no=r["section_no"],
                excerpt=r["excerpt"],
            )
            for r in rows
        ]

    @tenant_query
    async def translations(
        self, ctx: TenantContext, paper_id: UUID, lang: str, anchors: tuple[str, ...]
    ) -> dict[str, str]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            rows = await conn.fetch(_T_GET, ctx.user_id, paper_id, lang, list(anchors))
        return {r["anchor"]: r["text"] for r in rows if text_hash(r["source"]) == r["source_hash"]}

    @tenant_query
    async def translated(self, ctx: TenantContext, paper_id: UUID, lang: str) -> tuple[int, int]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            rows = await conn.fetch(_T_GET, ctx.user_id, paper_id, lang, None)
            total = await conn.fetchval(_T_TOTAL, ctx.user_id, paper_id)
        return sum(text_hash(r["source"]) == r["source_hash"] for r in rows), total

    @tenant_query
    async def save_translations(
        self,
        ctx: TenantContext,
        paper_id: UUID,
        lang: str,
        items: dict[str, str],
        author: str,
        now: datetime,
    ) -> int:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            rows = await conn.fetch(_B_ANCHORS, ctx.user_id, paper_id, list(items))
            await conn.executemany(
                _T_NEW,
                [
                    (
                        ctx.user_id,
                        paper_id,
                        r["anchor"],
                        lang,
                        items[r["anchor"]],
                        text_hash(r["text"]),
                        author[:80],
                        now,
                    )
                    for r in rows
                ],
            )
        return len(rows)

    @tenant_query
    async def marks(self, ctx: TenantContext, paper_id: UUID) -> list[Mark]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            rows = await conn.fetch(_A_LIST, ctx.user_id, paper_id)
            replies = await _replies(conn, ctx.user_id, [r["id"] for r in rows])
        return [_mark(r, tuple(replies.get(r["id"], ()))) for r in rows]

    @tenant_query
    async def save_mark(
        self, ctx: TenantContext, mark: Mark, now: datetime, *, expected: int | None = None
    ) -> Mark:
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                # The paper lock keeps a concurrent parse from replacing the quoted block.
                if await conn.fetchrow(_LOCK, ctx.user_id, mark.paper_id) is None:
                    raise PaperNotFound
                found = await conn.fetchrow(_B_ANCHORS, ctx.user_id, mark.paper_id, [mark.anchor])
                if found is None:
                    raise PaperNotFound
                mark = check_mark(mark, _block(found))
                if await conn.fetchval(_A_COUNT, ctx.user_id, mark.paper_id) >= MAX_MARKS:
                    raise PaperConflict(1)
                try:
                    row = await conn.fetchrow(
                        _A_NEW,
                        ctx.user_id,
                        mark.id,
                        mark.paper_id,
                        mark.anchor,
                        mark.kind,
                        mark.start,
                        mark.end,
                        mark.quote,
                        mark.category,
                        mark.summary,
                        mark.body,
                        mark.status,
                        dict(mark.created_by),
                        now,
                    )
                except asyncpg.UniqueViolationError:
                    raise PaperConflict(1) from None
            else:
                row = await conn.fetchrow(
                    _A_SET,
                    ctx.user_id,
                    mark.id,
                    mark.category,
                    mark.summary,
                    mark.body,
                    mark.status,
                    now,
                    expected,
                )
                if row is None:
                    current = await conn.fetchrow(_A_GET, ctx.user_id, mark.id)
                    raise PaperNotFound if current is None else PaperConflict(current["version"])
            assert row is not None
            replies = await _replies(conn, ctx.user_id, [mark.id])
        return _mark(row, tuple(replies.get(mark.id, ())))

    @tenant_query
    async def get_mark(self, ctx: TenantContext, mark_id: UUID) -> Mark:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_A_GET, ctx.user_id, mark_id)
            if row is None:
                raise PaperNotFound
            replies = await _replies(conn, ctx.user_id, [mark_id])
        return _mark(row, tuple(replies.get(mark_id, ())))

    @tenant_query
    async def delete_mark(self, ctx: TenantContext, mark_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_A_DEL, ctx.user_id, mark_id) is None:
                raise PaperNotFound

    @tenant_query
    async def add_reply(
        self, ctx: TenantContext, mark_id: UUID, reply: Reply, now: datetime
    ) -> Mark:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_A_LOCK, ctx.user_id, mark_id)
            if row is None or row["kind"] != "comment":
                raise PaperNotFound
            replies = (await _replies(conn, ctx.user_id, [mark_id])).get(mark_id, [])
            if len(replies) >= MAX_REPLIES:
                raise PaperConflict(row["version"])
            await conn.execute(
                _R_NEW, ctx.user_id, reply.id, mark_id, dict(reply.author), reply.body, now
            )
            replies = (await _replies(conn, ctx.user_id, [mark_id]))[mark_id]
        return _mark(row, tuple(replies))

    @tenant_query
    async def notes(
        self, ctx: TenantContext, *, scope_id: str | None = None, limit: int = 200
    ) -> list[NoteRow]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_NOTES, ctx.user_id, scope_id, limit)
            replies = await _replies(conn, ctx.user_id, [r["id"] for r in rows])
        return [
            NoteRow(
                mark=_mark(r, tuple(replies.get(r["id"], ()))),
                title=r["paper_title"],
                section_no=r["section_no"],
            )
            for r in rows
        ]

    @tenant_query
    async def reading_state(self, ctx: TenantContext, paper_id: UUID) -> ReadingState:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_S_GET, ctx.user_id, paper_id)
        if row is None:
            raise PaperNotFound
        return ReadingState(
            last_anchor=row["last_anchor"] or "",
            progress=round(row["progress"] or 0, 3),
            updated_at=row["updated_at"],
        )

    @tenant_query
    async def save_reading_state(
        self, ctx: TenantContext, paper_id: UUID, state: ReadingState, now: datetime
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_VERSION, ctx.user_id, paper_id) is None:
                raise PaperNotFound
            await conn.execute(
                _S_SET, ctx.user_id, paper_id, state.last_anchor, state.progress, now
            )
            await conn.execute(_STARTED, ctx.user_id, paper_id)

    @tenant_query
    async def formula_key(self, ctx: TenantContext) -> str | None:
        async with self._db.tenant_transaction(ctx) as conn:
            sealed = await conn.fetchval(_K_GET, ctx.user_id)
        if sealed is None:
            return None
        try:
            return str(unseal(self._db.action_keys, sealed, _key_aad(ctx))["key"])
        except (Unavailable, KeyError):
            return None  # The instance key changed; the reader has to enter it again.

    @tenant_query
    async def save_formula_key(self, ctx: TenantContext, key: str | None, now: datetime) -> None:
        sealed = key and seal(self._db.action_keys, {"key": key}, _key_aad(ctx), 1024)
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_K_SET, ctx.user_id, sealed or None, now)


def _key_aad(ctx: TenantContext) -> bytes:
    return b"paper-formula-key:" + ctx.user_id.bytes
