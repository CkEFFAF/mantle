"""Owner and project checked, bounded machine reads of the research archive."""

from dataclasses import replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .protocol import UnitOfWork
from .registry import tenant_query
from .research_lookup_protocol import LIMIT, PRIVATE, ResearchEntry, compact, validate_lookup
from .research_protocol import ResearchNotFound
from .research_refs import RELATIONS
from .research_refs_protocol import MAX_RELATIONS

_ACTIVE = """
    SELECT id FROM public.scopes WHERE owner_kind='user' AND owner_id=$1
      AND id=$2 AND kind='project' AND status='active' FOR SHARE
"""
# Never project arbitrary metadata, code, document contents or experiment logs.
# Filter private-looking text before matching it, even when a match would only return an id.
_DATA = """
WITH raw(kind,id,code,title,status,summary,idea_id) AS NOT MATERIALIZED (
    SELECT 'idea',id,slug,title,status,concat_ws(' ',origin,array_to_string(tags,' '),conclusion),NULL::uuid
    FROM public.research_ideas WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'variant',v.id,v.slug,v.title,v.status,
        concat_ws(' ',v.change_summary,v.result_summary),i.id
    FROM public.research_variants v JOIN public.research_ideas i
      ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE i.owner_id=$1 AND i.scope_id=$2
    UNION ALL SELECT 'finding',id,code,title,status,body,NULL
    FROM public.research_findings WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'claim',id,code,statement,status,note,NULL
    FROM public.research_claims WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'doc',d.id,d.code,i.name,d.kind,d.summary,NULL
    FROM public.research_docs d JOIN public.library_items i
      ON i.owner_id=d.owner_id AND i.id=d.entry_id AND i.scope_id=d.scope_id
    WHERE d.owner_id=$1 AND d.scope_id=$2 AND i.deleted_at IS NULL
    UNION ALL SELECT 'paper',id,'',title,reading_status,concat_ws(' ',venue,year::text),NULL
    FROM public.papers WHERE owner_id=$1 AND (scope_id IS NULL OR scope_id=$2)
), entries AS NOT MATERIALIZED (
    SELECT kind,id,
      CASE WHEN code ~* $3 THEN '' ELSE code END AS code,
      CASE WHEN title ~* $3 THEN '' ELSE title END AS title,status,
      CASE WHEN summary ~* $3 THEN '' ELSE summary END AS summary,idea_id
    FROM raw
)
"""
_IDEAS = (
    _DATA
    + """
    SELECT * FROM entries WHERE kind='idea' ORDER BY id LIMIT $4
"""
)
_IDEA = (
    _DATA
    + """
    SELECT * FROM entries WHERE (kind='idea' AND id=$5) OR (kind='variant' AND idea_id=$5)
    ORDER BY kind,id LIMIT $4
"""
)
_VARIANT = (
    _DATA
    + """
    SELECT * FROM entries WHERE kind='variant' AND id=$5 LIMIT $4
"""
)
_SEARCH = (
    _DATA
    + """
    SELECT * FROM entries
    WHERE strpos(lower(concat_ws(' ',code,title,status,summary)),lower($5::text))>0
    ORDER BY kind,id LIMIT $4
"""
)
# Generic links have no scope column. Resolve both typed endpoints from this
# project's live objects in one statement. Never resolve dst_key or follow a path.
_BACKLINKS = (
    _DATA
    + """
, objects AS NOT MATERIALIZED (
    SELECT * FROM entries
    UNION ALL SELECT 'baseline',id,code,method,source,'',NULL
    FROM public.research_baselines WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'snapshot',id,code,'',kind,'',NULL
    FROM public.research_snapshots WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'board',id,'',name,'','',NULL
    FROM public.research_boards WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'report',id,'','','','',NULL
    FROM public.research_reports WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'run',r.experiment_id,'','',e.status,'',i.id
    FROM public.research_runs r JOIN public.experiments e
      ON e.owner_id=r.owner_id AND e.id=r.experiment_id
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE r.owner_id=$1 AND i.scope_id=$2
    UNION ALL SELECT 'queue_item',q.id,'','',q.state,'',i.id
    FROM public.research_queue_items q JOIN public.research_variants v
      ON v.owner_id=q.owner_id AND v.id=q.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE q.owner_id=$1 AND q.scope_id=$2 AND i.scope_id=$2
), target AS (
    SELECT kind,id FROM objects WHERE id=$5 AND ($6::text IS NULL OR kind=$6)
), sources AS (
    SELECT DISTINCT o.*,l.rel FROM public.research_links l
    JOIN target t ON l.dst_kind=t.kind AND l.dst_id=t.id
    JOIN objects o ON l.src_kind=o.kind AND l.src_id=o.id
    WHERE l.owner_id=$1 ORDER BY kind,id,rel LIMIT $4
)
SELECT sources.* FROM target LEFT JOIN sources ON true
WHERE (SELECT count(*) FROM target)=1 ORDER BY sources.kind,sources.id,sources.rel
"""
)
_KINDS = _DATA + "SELECT array_agg(DISTINCT kind) FROM entries WHERE id=$4"


class PostgresResearchLookup:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def lookup(
        self,
        ctx: TenantContext,
        scope: str,
        operation: str,
        *,
        key: UUID | None = None,
        query: str | None = None,
        work: UnitOfWork | None = None,
    ) -> list[ResearchEntry]:
        validate_lookup(ctx, scope, operation, key, query)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if not await conn.fetchval(_ACTIVE, ctx.user_id, scope):
                raise ResearchNotFound
            args = (ctx.user_id, scope, PRIVATE, LIMIT)
            if operation == "research.ideas":
                rows = await conn.fetch(_IDEAS, *args)
            elif operation == "research.idea":
                rows = await conn.fetch(_IDEA, *args, key)
            elif operation == "research.variant":
                rows = await conn.fetch(_VARIANT, *args, key)
            elif operation == "research.search":
                rows = await conn.fetch(_SEARCH, *args, (query or "").strip())
            else:
                rows = await conn.fetch(_BACKLINKS, *args, key, query)
            if key is not None and not rows:
                raise ResearchNotFound
            found = [compact(ResearchEntry(**dict(row))) for row in rows if row["id"] is not None]
            if operation == "research.backlinks":
                found = await self._mentioned(conn, ctx, scope, key, query, found)
            return found

    async def _mentioned(
        self,
        conn: Connection,
        ctx: TenantContext,
        scope: str,
        key: UUID | None,
        kind: str | None,
        found: list[ResearchEntry],
    ) -> list[ResearchEntry]:
        """Add what names this entry in its text or in a column, as the owner's view does."""
        kinds = [kind] if kind else await conn.fetchval(_KINDS, ctx.user_id, scope, PRIVATE, key)
        known = {(item.kind, item.id, item.rel) for item in found}
        for name in kinds or ():
            for row in await conn.fetch(RELATIONS, ctx.user_id, scope, name, key, MAX_RELATIONS):
                if not row["outward"] and (row["kind"], row["id"], row["rel"]) not in known:
                    code = "" if ":" in row["ref"] else row["ref"].rpartition("/")[2]
                    item = ResearchEntry(
                        row["kind"], row["id"], code, row["title"], row["status"], row["summary"]
                    )
                    found.append(replace(compact(item), rel=row["rel"]))
        found.sort(key=lambda item: (item.kind, item.id, item.rel or ""))
        return found[:LIMIT]
