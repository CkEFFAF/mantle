"""Transaction-local projection of verified learning relationships (m31 §4.13)."""

from datetime import datetime
from uuid import UUID

from mantle.core.protocol import IdSource
from mantle.core.sensitivity import classify

from .database import Connection

_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('learning-knowledge:' || $1::text,0))"
_AFFECTED = """
    SELECT $2::uuid AS node_id UNION
    SELECT CASE WHEN src=$2 THEN dst ELSE src END FROM public.learn_links
    WHERE owner_id=$1 AND (src=$2 OR dst=$2) AND status='accepted' AND verified
"""
_WANT = "SELECT node_id,body FROM public.learning_knowledge($1::uuid,$2::uuid[])"
_CURRENT = """
    SELECT id,status,content,provenance->>'source' AS source FROM public.memory_items
    WHERE owner_id=$1 AND owner_kind='user' AND kind='knowledge' AND scope_id=$2
      AND ($3::text[] IS NULL OR provenance->>'source'=ANY($3))
    ORDER BY id FOR UPDATE
"""
_CREATE = """
    INSERT INTO public.memory_items
        (owner_id,owner_kind,id,scope_id,kind,content,trust,provenance,
         tier,created_at,updated_at,sensitivity)
    VALUES ($1,'user',$2,$3,'knowledge',$4,'untrusted',
            jsonb_build_object('kind','system','source',$5::text,'ref',$6::text),
            'tentative',$7,$7,$8)
"""
_CHANGE = """
    UPDATE public.memory_items SET status=$3,content=$4,version=version+1,
        updated_at=greatest(updated_at,$5),sensitivity=CASE
            WHEN $6='sensitive' THEN 'sensitive' ELSE sensitivity END
    WHERE owner_id=$1 AND owner_kind='user' AND id=$2 AND kind='knowledge'
        AND status IN ('active','expired')
"""
_REMOVE_VECTORS = """
    DELETE FROM public.memory_embeddings
    WHERE owner_id=$1 AND owner_kind='user' AND memory_id=ANY($2::uuid[])
"""


async def lock_graph(conn: Connection, user: UUID) -> None:
    # The same connected node may be affected by changes to different links.
    # Take the owner lock before reading either the old endpoints or the graph.
    await conn.execute(_LOCK, str(user))


async def affected_nodes(conn: Connection, user: UUID, node_id: UUID) -> list[UUID]:
    return [r["node_id"] for r in await conn.fetch(_AFFECTED, user, node_id)]


async def sync_knowledge(
    conn: Connection, user: UUID, ids: IdSource, now: datetime, nodes: list[UUID] | None = None
) -> None:
    """Caller holds lock_graph. A null node list is for initial hub creation only."""
    if nodes == []:
        return
    hub = f"user:{user}/domain:learning/project:hub"
    sources = [f"learn.node:{node}" for node in nodes] if nodes is not None else None
    desired = {f"learn.node:{r['node_id']}": r for r in await conn.fetch(_WANT, user, nodes)}
    updates = []
    for row in await conn.fetch(_CURRENT, user, hub, sources):
        target = desired.pop(row["source"], None)
        if row["status"] not in ("active", "expired"):
            continue  # Explicit removal or archival takes precedence.
        status = "active" if target else "expired"
        body = target["body"] if target else "[withdrawn]"
        if row["status"] != status or row["content"] != body:
            updates.append((user, row["id"], status, body, now, classify(body)))
    if updates:
        await conn.executemany(_CHANGE, updates)
        await conn.execute(_REMOVE_VECTORS, user, [row[1] for row in updates])
    if desired:
        await conn.executemany(
            _CREATE,
            [
                (
                    user,
                    ids(),
                    hub,
                    item["body"],
                    source,
                    f"learn_node:{item['node_id']}",
                    now,
                    classify(item["body"]),
                )
                for source, item in desired.items()
            ],
        )
