"""Private workspace name searches. All filters run before the per-type limit."""

from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .search_protocol import Match, Source, case_pairs, term

# Resolve paths using live roots only. Restrict every recursive step to the
# same owner and scope, excluding the entire contents of trashed folders.
_FILES = """
WITH RECURSIVE tree AS (
    SELECT i.id,i.scope_id,i.name,i.kind,i.updated_at,('/'||i.name) COLLATE "C" AS path
    FROM public.library_items i
    JOIN public.scopes s ON s.id=i.scope_id AND s.owner_id=i.owner_id AND s.owner_kind='user'
    WHERE i.owner_id=$1 AND i.parent_id IS NULL AND i.deleted_at IS NULL AND s.status='active'
    UNION ALL
    SELECT c.id,c.scope_id,c.name,c.kind,c.updated_at,t.path||'/'||c.name
    FROM tree t JOIN public.library_items c ON c.parent_id=t.id AND c.scope_id=t.scope_id
    WHERE c.owner_id=$1 AND c.deleted_at IS NULL AND t.kind='folder'
)
SELECT id,scope_id,name AS title,path AS snippet,updated_at,path FROM tree
WHERE kind='file' AND strpos(lower(translate(path,$4,$5)),$2)>0
ORDER BY (lower(translate(name,$4,$5))=$2) DESC,(strpos(lower(translate(name,$4,$5)),$2)=1) DESC,
         (strpos(lower(translate(name,$4,$5)),$2)>0) DESC,updated_at DESC,id LIMIT $3
"""
_TASKS = """
SELECT id,coalesce(scope_id,'user:'||owner_id::text) AS scope_id,title,
       left(description,200) AS snippet,updated_at
FROM public.tasks WHERE owner_id=$1
  AND (strpos(lower(translate(title,$4,$5)),$2)>0 OR strpos(lower(translate(description,$4,$5)),$2)>0)
ORDER BY (lower(translate(title,$4,$5))=$2) DESC,(strpos(lower(translate(title,$4,$5)),$2)=1) DESC,
         (strpos(lower(translate(title,$4,$5)),$2)>0) DESC,updated_at DESC,id LIMIT $3
"""
_BOTS = """
SELECT id,scope_id,name AS title,slug AS snippet,updated_at
FROM public.bots WHERE owner_id=$1 AND (strpos(lower(translate(name,$4,$5)),$2)>0 OR strpos(lower(translate(slug,$4,$5)),$2)>0)
ORDER BY (lower(translate(name,$4,$5))=$2) DESC,(strpos(lower(translate(name,$4,$5)),$2)=1) DESC,
         (strpos(lower(translate(name,$4,$5)),$2)>0) DESC,updated_at DESC,id LIMIT $3
"""
# RLS limits groups to the principal's snapshot. The existing membership
# function rechecks the reader against current membership in each group.
_PEERS = """
WITH peers AS (
    SELECT DISTINCT ON (m.user_id) m.user_id AS id, 'group:'||g.id::text AS scope_id,
           m.username AS title, '' AS snippet, m.updated_at
    FROM public.groups g CROSS JOIN LATERAL public.mantle_group_members(g.id) m
    WHERE m.user_id<>$1 AND strpos(lower(translate(m.username,$4,$5)),$2)>0
    ORDER BY m.user_id,m.updated_at DESC,g.id
)
SELECT * FROM peers ORDER BY (lower(translate(title,$4,$5))=$2) DESC,(strpos(lower(translate(title,$4,$5)),$2)=1) DESC,
    updated_at DESC,id LIMIT $3
"""
_QUERIES = {"file": _FILES, "task": _TASKS, "bot": _BOTS, "user": _PEERS}


class PostgresDirectory:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def lookup(self, ctx: TenantContext, kind: Source, query: str, limit: int) -> list[Match]:
        value = term(query)
        if kind == "user" and not ctx.group_ids:
            return []
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _QUERIES[kind],
                ctx.user_id,
                value,
                max(1, min(limit, 50)),
                *case_pairs(value),
            )
        return [Match(**dict(row)) for row in rows]
