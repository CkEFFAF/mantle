"""PostgreSQL view of research objects and everything that connects them (0019 §3).

Connections are read from where they were written: ``[[...]]`` in any text, columns that name another
object, and links made by hand. Nothing is kept twice, so every way of saving a text is covered.
"""

import json
from collections.abc import Sequence
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .registry import tenant_query
from .research_protocol import ResearchNotFound, check_scope
from .research_refs_protocol import (
    MAX_FOUND,
    MAX_REFS,
    MAX_RELATIONS,
    REF_KINDS,
    Excerpt,
    Ref,
    RefCard,
    RefEntry,
    RefKind,
    Relation,
    Resolved,
)

_OBJECTS = """
WITH objects(kind,id,ref,title,status,summary,updated_at) AS NOT MATERIALIZED (
    SELECT 'idea',id,slug,title,status,origin,updated_at
    FROM public.research_ideas WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'variant',v.id,i.slug||'/'||v.slug,v.title,v.status,
        concat_ws(' → ',nullif(v.change_summary,''),nullif(v.result_summary,'')),v.updated_at
    FROM public.research_variants v JOIN public.research_ideas i
      ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE i.owner_id=$1 AND i.scope_id=$2
    UNION ALL SELECT 'finding',id,code,title,status,body,updated_at
    FROM public.research_findings WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'claim',id,code,statement,status,note,updated_at
    FROM public.research_claims WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'doc',d.id,d.code,regexp_replace(i.name,'\\.md$','','i'),d.kind,d.summary,
        d.revised_at
    FROM public.research_docs d JOIN public.library_items i
      ON i.owner_id=d.owner_id AND i.id=d.entry_id AND i.scope_id=d.scope_id
    WHERE d.owner_id=$1 AND d.scope_id=$2 AND i.deleted_at IS NULL
    UNION ALL SELECT 'baseline',id,code,method,source,citation,updated_at
    FROM public.research_baselines WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'snapshot',s.id,s.code,coalesce(nullif(s.spec->>'title',''),s.code),s.kind,'',
        s.created_at
    FROM public.research_snapshots s WHERE s.owner_id=$1 AND s.scope_id=$2 AND NOT EXISTS (
        SELECT FROM public.research_snapshots n WHERE n.owner_id=s.owner_id
          AND n.scope_id=s.scope_id AND n.code=s.code AND n.version_no>s.version_no)
    UNION ALL SELECT 'board',id,'board:'||id,name,'','',updated_at
    FROM public.research_boards WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'report',id,'report:'||id,to_char(period_start,'YYYY-MM-DD'),'','',created_at
    FROM public.research_reports WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'run',r.experiment_id,'run:'||r.experiment_id,e.name,e.status,
        concat_ws(' ',i.slug||'/'||v.slug,nullif(r.end_note,'')),e.updated_at
    FROM public.research_runs r JOIN public.experiments e
      ON e.owner_id=r.owner_id AND e.id=r.experiment_id
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE r.owner_id=$1 AND i.scope_id=$2
    UNION ALL SELECT 'paper',id,'paper:'||id,title,reading_status,
        concat_ws(' · ',nullif(venue,''),year::text,'arXiv:'||arxiv_id),updated_at
    FROM public.papers WHERE owner_id=$1 AND (scope_id IS NULL OR scope_id=$2)
)
"""
_ENTRY = "kind,id,ref,left(title,300) AS title,status,left(summary,400) AS summary,updated_at"
_SEARCH = (
    _OBJECTS
    + "SELECT "
    + _ENTRY
    + """ FROM objects
    WHERE (cardinality($4::text[])=0 OR kind=ANY($4))
      AND ($3='' OR strpos(lower(concat_ws(' ',ref,title,summary)),lower($3))>0)
    ORDER BY CASE WHEN lower(ref)=lower($3) THEN 0 WHEN strpos(lower(ref),lower($3))=1 THEN 1
      WHEN strpos(lower(title),lower($3))>0 THEN 2 ELSE 3 END,updated_at DESC,id
    LIMIT $5
"""
)
_RESOLVE = (
    _OBJECTS
    + "SELECT "
    + _ENTRY
    + " FROM objects WHERE ref=ANY($3::text[]) OR (kind,id) IN ("
    + "SELECT * FROM unnest($4::text[],$5::uuid[]))"
)
_CARD = _OBJECTS + "SELECT " + _ENTRY + " FROM objects WHERE kind=$3 AND id=$4"
_EXCERPTS = """
    SELECT b.paper_id,b.anchor,b.kind,b.page,b.number,
        left(coalesce(nullif(b.text,''),nullif(b.caption,''),b.latex,''),600) AS text
    FROM public.paper_blocks b JOIN public.papers p
      ON (p.owner_id,p.owner_kind,p.id)=(b.owner_id,b.owner_kind,b.paper_id)
    WHERE b.owner_id=$1 AND (p.scope_id IS NULL OR p.scope_id=$2)
      AND (b.paper_id,b.anchor) IN (SELECT * FROM unnest($3::uuid[],$4::text[]))
"""
RELATIONS = (
    # Read once here: every connection is looked up among them.
    _OBJECTS.replace("NOT MATERIALIZED", "MATERIALIZED")
    + r"""
, texts(kind,id,body) AS NOT MATERIALIZED (
    SELECT 'idea',id,origin||E'\n'||conclusion FROM public.research_ideas
    WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'variant',v.id,v.change_summary||E'\n'||v.result_summary
    FROM public.research_variants v JOIN public.research_ideas i
      ON i.owner_id=v.owner_id AND i.id=v.idea_id WHERE i.owner_id=$1 AND i.scope_id=$2
    UNION ALL SELECT 'finding',id,body FROM public.research_findings
    WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'claim',id,statement||E'\n'||note FROM public.research_claims
    WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'baseline',id,citation FROM public.research_baselines
    WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'report',id,body FROM public.research_reports
    WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'run',experiment_id,end_note||E'\n'||outcome_note FROM public.research_runs
    WHERE owner_id=$1
    UNION ALL SELECT 'paper',p.id,a.body FROM public.paper_annotations a JOIN public.papers p
      ON p.owner_id=a.owner_id AND p.id=a.paper_id
    WHERE a.owner_id=$1 AND a.status<>'rejected' AND (p.scope_id IS NULL OR p.scope_id=$2)
    UNION ALL SELECT 'doc',d.id,b.extracted_text
    FROM public.research_docs d
    JOIN public.library_items i ON i.owner_id=d.owner_id AND i.id=d.entry_id
    JOIN public.file_versions v
      ON v.owner_id=i.owner_id AND v.item_id=i.id AND v.id=i.current_version_id
    JOIN public.blobs b ON b.owner_id=v.owner_id AND b.sha256=v.blob_sha256
    WHERE d.owner_id=$1 AND d.scope_id=$2 AND i.deleted_at IS NULL AND b.encrypted IS FALSE
), cited(ref,mark) AS MATERIALIZED (
    SELECT ref,'s'||number FROM public.research_citations
    WHERE owner_id=$1 AND scope_id=$2 AND ref<>''
), aimed(mark) AS MATERIALIZED (
    SELECT mark FROM cited
    WHERE split_part(ref,'#',1)=(SELECT ref FROM objects WHERE kind=$3 AND id=$4)
), near(kind,id,body) AS MATERIALIZED (
    -- Only its own text and the texts that name it are taken apart; a library can be long.
    SELECT t.kind,t.id,t.body FROM texts t WHERE (t.kind=$3 AND t.id=$4)
       OR strpos(t.body,(SELECT ref FROM objects WHERE kind=$3 AND id=$4))>0
       OR EXISTS (SELECT FROM aimed a WHERE strpos(t.body,a.mark)>0)
), mentions(kind,id,raw) AS MATERIALIZED (
    SELECT DISTINCT t.kind,t.id,btrim(m[1]) FROM near t
    CROSS JOIN LATERAL regexp_matches(t.body,'\[\[([^\[\]\n]{1,160})\]\]','g') AS m
    -- A checked quote (0019 §4) names its source by number.
    UNION SELECT n.kind,n.id,c.ref FROM (
        SELECT DISTINCT t.kind,t.id,unnest(regexp_split_to_array(m[1],'[^s0-9]+')) AS mark
        FROM near t CROSS JOIN LATERAL regexp_matches(t.body,'\[\^([^\]\n]{1,200})\]','g') AS m
    ) n JOIN cited c ON c.mark=n.mark
), edges(src_kind,src_id,dst_kind,dst_id,rel,anchor) AS (
    SELECT m.kind,m.id,o.kind,o.id,'mentions',
        CASE WHEN o.kind='paper' THEN split_part(m.raw,'#',2) ELSE '' END
    FROM mentions m JOIN objects o
      ON o.ref=CASE WHEN m.raw LIKE 'paper:%' THEN split_part(m.raw,'#',1) ELSE m.raw END
    UNION SELECT l.src_kind,coalesce(d.id,l.src_id),l.dst_kind,l.dst_id,l.rel,''
    FROM public.research_links l
    -- Drafts name the document itself, not its entry in the research library.
    LEFT JOIN public.research_docs d
      ON l.src_kind='doc' AND d.owner_id=l.owner_id AND d.scope_id=$2 AND d.entry_id=l.src_id
    WHERE l.owner_id=$1 AND l.dst_id IS NOT NULL AND l.origin<>'mention'
    UNION SELECT 'claim',c.id,'paper',p.id,'about',c.anchor
    FROM public.research_claims c JOIN public.papers p ON p.owner_id=c.owner_id
      AND (c.paper_id=p.id::text OR lower(c.paper_id)=lower(p.title))
    WHERE c.owner_id=$1 AND c.scope_id=$2
    UNION SELECT 'run',experiment_id,'variant',variant_id,'run_of',''
    FROM public.research_runs WHERE owner_id=$1 AND variant_id IS NOT NULL
    UNION SELECT 'board',id,'baseline',baseline_id,'compares',''
    FROM public.research_boards WHERE owner_id=$1 AND scope_id=$2 AND baseline_id IS NOT NULL
    UNION SELECT 'report',r.id,o.kind,o.id,'mentions',''
    FROM public.research_reports r
    CROSS JOIN LATERAL jsonb_array_elements_text(r.sources) s(id)
    JOIN objects o ON o.id::text=s.id
    WHERE r.owner_id=$1 AND r.scope_id=$2
), found(outward,kind,id,ref,title,status,summary,updated_at,rel,anchor) AS (
    SELECT true,o.*,e.rel,e.anchor FROM edges e JOIN objects o
      ON o.kind=e.dst_kind AND o.id=e.dst_id WHERE e.src_kind=$3 AND e.src_id=$4
    UNION ALL SELECT false,o.*,e.rel,e.anchor FROM edges e JOIN objects o
      ON o.kind=e.src_kind AND o.id=e.src_id WHERE e.dst_kind=$3 AND e.dst_id=$4
)
SELECT outward,"""
    + _ENTRY
    + """,rel,anchor FROM found WHERE (kind,id)<>($3,$4)
    ORDER BY outward DESC,kind,ref,rel,anchor LIMIT $5
"""
)
# What the small window shows of each kind, and the few facts beside it.
BODIES: dict[str, str] = {
    "idea": """SELECT origin AS a,conclusion AS b,
        jsonb_build_object('tags',to_jsonb(tags)) AS facts
        FROM public.research_ideas WHERE owner_id=$1 AND id=$2""",
    "variant": """SELECT change_summary AS a,result_summary AS b,
        jsonb_build_object('metric',key_metric) AS facts
        FROM public.research_variants WHERE owner_id=$1 AND id=$2""",
    "finding": """SELECT body AS a,'' AS b,jsonb_build_object('kind',kind) AS facts
        FROM public.research_findings WHERE owner_id=$1 AND id=$2""",
    "claim": """SELECT note AS a,'' AS b,
        jsonb_build_object('paper',paper_id,'anchor',anchor) AS facts
        FROM public.research_claims WHERE owner_id=$1 AND id=$2""",
    "doc": """SELECT '' AS a,'' AS b,
        jsonb_build_object('entry_id',entry_id,'onboarding',bot_onboarding) AS facts
        FROM public.research_docs WHERE owner_id=$1 AND id=$2""",
    "baseline": """SELECT citation AS a,'' AS b,jsonb_build_object('metrics',metrics,
        'split',split,'eval_set',eval_set) AS facts
        FROM public.research_baselines WHERE owner_id=$1 AND id=$2""",
    "snapshot": """SELECT '' AS a,'' AS b,jsonb_build_object('version',version_no) AS facts
        FROM public.research_snapshots WHERE owner_id=$1 AND id=$2""",
    "board": """SELECT '' AS a,'' AS b,'{}'::jsonb AS facts
        FROM public.research_boards WHERE owner_id=$1 AND id=$2""",
    "report": """SELECT left(body,60000) AS a,'' AS b,'{}'::jsonb AS facts
        FROM public.research_reports WHERE owner_id=$1 AND id=$2""",
    "run": """SELECT concat_ws(E'\\n\\n',nullif(r.end_note,''),nullif(r.outcome_note,'')) AS a,
        '' AS b,jsonb_build_object('end_reason',r.end_reason,'variant_id',r.variant_id,
            'metrics',e.summary) AS facts
        FROM public.research_runs r JOIN public.experiments e
          ON e.owner_id=r.owner_id AND e.id=r.experiment_id
        WHERE r.owner_id=$1 AND r.experiment_id=$2""",
    "paper": """SELECT '' AS a,'' AS b,
        jsonb_build_object('authors',authors,'venue',venue,'year',year) AS facts
        FROM public.papers WHERE owner_id=$1 AND id=$2""",
}


def entry(row: asyncpg.Record) -> RefEntry:
    return RefEntry(
        cast(RefKind, row["kind"]),
        row["id"],
        row["ref"],
        " ".join(row["title"].split()),
        row["status"],
        " ".join(row["summary"].split()),
        row["updated_at"],
    )


def _labels(row: asyncpg.Record) -> Excerpt:
    return Excerpt(row["text"], row["page"], row["kind"], row["number"] or "")


class PostgresResearchRefs:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def search(
        self, ctx: TenantContext, scope: str, query: str, kinds: Sequence[RefKind] = ()
    ) -> list[RefEntry]:
        check_scope(ctx, scope)
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _SEARCH, ctx.user_id, scope, query.strip(), list(kinds), MAX_FOUND
            )
        return [entry(row) for row in rows]

    async def _excerpts(
        self, conn: Connection, ctx: TenantContext, scope: str, refs: Sequence[Ref]
    ) -> dict[tuple[UUID, str], Excerpt]:
        wanted = [(ref.id, ref.anchor) for ref in refs if ref.id is not None and ref.anchor]
        if not wanted:
            return {}
        rows = await conn.fetch(
            _EXCERPTS, ctx.user_id, scope, [w[0] for w in wanted], [w[1] for w in wanted]
        )
        return {(row["paper_id"], row["anchor"]): _labels(row) for row in rows}

    @tenant_query
    async def resolve(self, ctx: TenantContext, scope: str, refs: Sequence[Ref]) -> list[Resolved]:
        check_scope(ctx, scope)
        refs = refs[:MAX_REFS]
        typed = [ref for ref in refs if ref.id is not None]
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _RESOLVE,
                ctx.user_id,
                scope,
                [ref.raw for ref in refs if ref.id is None],
                [ref.kind for ref in typed],
                [ref.id for ref in typed],
            )
            excerpts = await self._excerpts(conn, ctx, scope, refs)
        entries = [entry(row) for row in rows]
        by_id = {(e.kind, e.id): e for e in entries}
        by_ref = {(e.kind, e.ref): e for e in entries}
        return [
            Resolved(
                ref.raw,
                by_ref.get((ref.kind, ref.raw))
                if ref.id is None
                else by_id.get((ref.kind, ref.id)),
                None if ref.id is None else excerpts.get((ref.id, ref.anchor)),
            )
            for ref in refs
        ]

    @tenant_query
    async def card(self, ctx: TenantContext, scope: str, kind: RefKind, key: UUID) -> RefCard:
        check_scope(ctx, scope)
        if kind not in REF_KINDS:
            raise ResearchNotFound
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_CARD, ctx.user_id, scope, kind, key)
            more = None if row is None else await conn.fetchrow(BODIES[kind], ctx.user_id, key)
            if row is None or more is None:
                raise ResearchNotFound
            shown = entry(row)
            rows = await conn.fetch(RELATIONS, ctx.user_id, scope, kind, key, MAX_RELATIONS)
        facts = more["facts"]
        related = [(r["outward"], Relation(entry(r), r["rel"], r["anchor"])) for r in rows]
        return RefCard(
            shown,
            "\n\n".join(part for part in (more["a"], more["b"]) if part),
            cast(JsonObject, json.loads(facts) if isinstance(facts, str) else facts),
            tuple(relation for outward, relation in related if outward),
            tuple(relation for outward, relation in related if not outward),
        )
