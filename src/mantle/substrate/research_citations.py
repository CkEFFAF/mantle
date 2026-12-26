"""PostgreSQL store of checked quotes, and the texts they are checked against (0112)."""

import json
from collections.abc import Mapping, Sequence
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .protocol import UnitOfWork
from .registry import tenant_query
from .research_citations_protocol import MAX_COPIES, MAX_MARKS, Citation, Material
from .research_protocol import check_scope
from .research_refs import BODIES, PostgresResearchRefs
from .research_refs_protocol import Ref, RefEntry, RefKind

_COLUMNS = """id,scope_id,number,bot_id,ref,device_id,device_name,path,line,quote,sha256,checked_at,
    EXISTS (SELECT FROM public.research_cited_files f
        WHERE f.owner_id=research_citations.owner_id
          AND f.sha256=research_citations.sha256) AS kept"""
_COPY_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended($1::text,115))"
_COPY = """
    INSERT INTO public.research_cited_files(owner_kind,owner_id,sha256,size,content,created_at)
    SELECT 'user',$1,$2,$3,$4,$5
    WHERE (SELECT coalesce(sum(size),0) FROM public.research_cited_files WHERE owner_id=$1)
        + $3::integer <= $6::bigint
    ON CONFLICT (owner_id,sha256) DO NOTHING
"""
_WAS = """
    SELECT sha256 FROM public.research_citations
    WHERE owner_id=$1 AND scope_id=$2 AND ref=$3 AND device_id IS NOT DISTINCT FROM $4
      AND path=$5 AND quote=$6
"""
_UNUSED = """
    DELETE FROM public.research_cited_files f WHERE f.owner_id=$1 AND f.sha256=$2
      AND NOT EXISTS (SELECT FROM public.research_citations c
          WHERE c.owner_id=$1 AND c.sha256=$2)
"""
_CONTENT = "SELECT content FROM public.research_cited_files WHERE owner_id=$1 AND sha256=$2"
_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended($1::text||' '||$2::text,112))"
_AGAIN = (
    """
    UPDATE public.research_citations SET checked_at=$7,line=$8,sha256=$9,device_name=$10
    WHERE owner_id=$1 AND scope_id=$2 AND ref=$3 AND device_id IS NOT DISTINCT FROM $4
      AND path=$5 AND quote=$6
    RETURNING """
    + _COLUMNS
)
_ADD = (
    """
    INSERT INTO public.research_citations(owner_kind,owner_id,id,scope_id,number,bot_id,ref,
        device_id,device_name,path,line,quote,sha256,checked_at)
    SELECT 'user',$1,$2,$3,coalesce(max(number),0)+1,$4,$5,$6,$7,$8,$9,$10,$11,$12
    FROM public.research_citations WHERE owner_id=$1 AND scope_id=$3
    RETURNING """
    + _COLUMNS
)
_NUMBERED = (
    "SELECT "
    + _COLUMNS
    + """ FROM public.research_citations
    WHERE owner_id=$1 AND scope_id=$2 AND number=ANY($3::integer[]) ORDER BY number"""
)
_DOC_TEXT = """
    SELECT b.extracted_text FROM public.research_docs d
    JOIN public.library_items i ON i.owner_id=d.owner_id AND i.id=d.entry_id
    JOIN public.file_versions v
      ON v.owner_id=i.owner_id AND v.item_id=i.id AND v.id=i.current_version_id
    JOIN public.blobs b ON b.owner_id=v.owner_id AND b.sha256=v.blob_sha256
    WHERE d.owner_id=$1 AND d.id=$2 AND i.deleted_at IS NULL AND b.encrypted IS FALSE
"""
_BLOCKS = """
    SELECT anchor,concat_ws(E'\\n',nullif(text,''),nullif(caption,''),nullif(latex,'')) AS text
    FROM public.paper_blocks
    WHERE owner_id=$1 AND paper_id=$2 AND (cardinality($3::text[])=0 OR anchor=ANY($3))
    ORDER BY seq
"""
_RUN = "SELECT config,notes FROM public.experiments WHERE owner_id=$1 AND id=$2"
_METRICS = """
    SELECT key,(array_agg(value ORDER BY step DESC))[1] AS last,min(value) AS low,max(value) AS high
    FROM public.experiment_metrics WHERE owner_id=$1 AND experiment_id=$2 GROUP BY key
"""


def _citation(row: asyncpg.Record) -> Citation:
    return Citation(**dict(row))


def _flat(value: object, name: str, out: dict[str, object]) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            _flat(child, f"{name}.{key}" if name else str(key), out)
    elif value is not None and not isinstance(value, list):
        out[name] = value


def _loaded(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


class PostgresCitationStore:
    def __init__(self, database: Database) -> None:
        self._db = database
        self._refs = PostgresResearchRefs(database)

    @tenant_query
    async def material(
        self, ctx: TenantContext, scope: str, refs: Sequence[Ref]
    ) -> list[Material | None]:
        found = await self._refs.resolve(ctx, scope, refs)
        wanted: dict[tuple[str, UUID], set[str]] = {}
        for ref, row in zip(refs, found, strict=True):
            if row.entry is not None:
                wanted.setdefault((row.entry.kind, row.entry.id), set()).add(ref.anchor)
        ready: dict[tuple[str, UUID], Material] = {}
        async with self._db.tenant_transaction(ctx) as conn:
            for row in found:
                key = (row.entry.kind, row.entry.id) if row.entry else None
                if row.entry and key and key not in ready:
                    ready[key] = await self._read(conn, ctx, row.entry, wanted[key])
        return [ready[row.entry.kind, row.entry.id] if row.entry else None for row in found]

    @tenant_query
    async def listed(self, ctx: TenantContext, scope: str, kinds: Sequence[RefKind]) -> list[str]:
        return [row.ref for row in await self._refs.search(ctx, scope, "", kinds)]

    async def _read(
        self, conn: Connection, ctx: TenantContext, entry: RefEntry, anchors: set[str]
    ) -> Material:
        if entry.kind == "paper":
            # Without a paragraph the whole paper is looked through.
            named = [] if "" in anchors else sorted(anchors)
            rows = await conn.fetch(_BLOCKS, ctx.user_id, entry.id, named)
            return Material(entry, tuple((r["anchor"], r["text"]) for r in rows))
        texts = [entry.title]
        facts: dict[str, object] = {}
        values: dict[str, tuple[float, ...]] = {}
        more = await conn.fetchrow(BODIES[entry.kind], ctx.user_id, entry.id)
        if more is not None:
            texts += [more["a"], more["b"]]
            data = _loaded(more["facts"])
            if isinstance(data, Mapping):
                for name in ("metric", "metrics"):
                    _flat(data.get(name), "", facts)
        if entry.kind == "doc":
            texts.append(await conn.fetchval(_DOC_TEXT, ctx.user_id, entry.id) or "")
        if entry.kind == "run":
            run = await conn.fetchrow(_RUN, ctx.user_id, entry.id)
            if run is not None:
                texts.append(run["notes"])
                _flat(_loaded(run["config"]), "", facts)
            for r in await conn.fetch(_METRICS, ctx.user_id, entry.id):
                values[r["key"]] = (r["last"], r["low"], r["high"])
        texts += [f"{name} = {value}" for name, value in facts.items()]
        for name, value in facts.items():
            if isinstance(value, int | float) and not isinstance(value, bool):
                values[name] = (*values.get(name, ()), float(value))
        return Material(entry, tuple(("", text) for text in texts if text), values)

    @tenant_query
    async def keep(
        self,
        ctx: TenantContext,
        draft: Citation,
        work: UnitOfWork | None = None,
        *,
        text: str | None = None,
    ) -> Citation:
        check_scope(ctx, draft.scope_id)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.execute(_LOCK, str(ctx.user_id), draft.scope_id)
            before = None
            if draft.sha256 is not None:
                # Projects share copies: one may not drop what another is about to use.
                await conn.execute(_COPY_LOCK, str(ctx.user_id))
                before = await conn.fetchval(
                    _WAS,
                    ctx.user_id,
                    draft.scope_id,
                    draft.ref,
                    draft.device_id,
                    draft.path,
                    draft.quote,
                )
                # PostgreSQL has no text with NUL; such a file is hardly one to read.
                if text is not None and "\x00" not in text:
                    await conn.execute(
                        _COPY,
                        ctx.user_id,
                        draft.sha256,
                        len(text.encode()),
                        text,
                        draft.checked_at,
                        MAX_COPIES,
                    )
            row = await conn.fetchrow(
                _AGAIN,
                ctx.user_id,
                draft.scope_id,
                draft.ref,
                draft.device_id,
                draft.path,
                draft.quote,
                draft.checked_at,
                draft.line,
                draft.sha256,
                draft.device_name,
            )
            if row is None:
                row = await conn.fetchrow(
                    _ADD,
                    ctx.user_id,
                    draft.id,
                    draft.scope_id,
                    draft.bot_id,
                    draft.ref,
                    draft.device_id,
                    draft.device_name,
                    draft.path,
                    draft.line,
                    draft.quote,
                    draft.sha256,
                    draft.checked_at,
                )
            if before is not None and before != draft.sha256:
                await conn.execute(_UNUSED, ctx.user_id, before)
        assert row is not None
        return _citation(row)

    @tenant_query
    async def copy(self, ctx: TenantContext, scope: str, number: int) -> tuple[Citation, str]:
        check_scope(ctx, scope)
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_NUMBERED, ctx.user_id, scope, [number])
            found = (
                None if row is None else await conn.fetchrow(_CONTENT, ctx.user_id, row["sha256"])
            )
        if row is None or found is None:
            raise LookupError("copy")
        return _citation(row), found["content"]

    @tenant_query
    async def numbered(
        self,
        ctx: TenantContext,
        scope: str,
        numbers: Sequence[int],
        work: UnitOfWork | None = None,
    ) -> list[Citation]:
        check_scope(ctx, scope)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            rows = await conn.fetch(_NUMBERED, ctx.user_id, scope, list(numbers[:MAX_MARKS]))
        return [_citation(row) for row in rows]
