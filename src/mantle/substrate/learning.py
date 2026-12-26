"""PostgreSQL knowledge web (0057). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.clock import SystemClock
from mantle.core.ids import UUID7Source
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .learning_knowledge import affected_nodes, lock_graph, sync_knowledge
from .learning_protocol import (
    Evidence,
    KnownRelation,
    LearningConflict,
    LearningNotFound,
    Link,
    LinkStatus,
    Membership,
    Node,
    Settings,
    Source,
    SourceStatus,
    Space,
    SpaceInUse,
    check_link,
    check_node,
    check_settings,
    check_source,
    check_space,
)
from .memory_access_record import record_reads
from .protocol import Owner, UnitOfWork
from .registry import tenant_query

_SPACE = "id,title,kind,trunk_order,version,created_at"
_SPACES = (
    "SELECT " + _SPACE + " FROM public.learn_spaces WHERE owner_id=$1"
    " ORDER BY created_at, id LIMIT 100"
)
_SPACE_NEW = (
    "INSERT INTO public.learn_spaces(owner_kind,owner_id,id,title,kind,trunk_order,created_at,"
    "updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$6) RETURNING " + _SPACE
)
_SPACE_SET = (
    "UPDATE public.learn_spaces SET title=$3,kind=$4,trunk_order=$5,updated_at=$6,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$7 RETURNING " + _SPACE
)
_SPACE_VERSION = "SELECT version FROM public.learn_spaces WHERE owner_id=$1 AND id=$2"
_SPACE_NODES = "SELECT node_id FROM public.learn_memberships WHERE owner_id=$1 AND space_id=$2"
_SPACE_LOCK = "SELECT version FROM public.learn_spaces WHERE owner_id=$1 AND id=$2 FOR UPDATE"
_SPACE_BOOKS = (
    "SELECT EXISTS(SELECT 1 FROM public.learn_books"
    " WHERE owner_id=$1 AND space_id=$2 AND status<>'archived')"
)
_SPACE_USED = (
    "SELECT EXISTS(SELECT 1 FROM public.learn_books WHERE owner_id=$1 AND space_id=$2)"
    " OR EXISTS(SELECT 1 FROM public.learn_memberships WHERE owner_id=$1 AND space_id=$2)"
    " OR EXISTS(SELECT 1 FROM public.learn_notes WHERE owner_id=$1 AND space_id=$2)"
    " OR EXISTS(SELECT 1 FROM public.learn_visuals WHERE owner_id=$1 AND space_id=$2)"
    " OR EXISTS(SELECT 1 FROM public.learn_sources WHERE owner_id=$1 AND space_id=$2)"
)
_SPACE_DEL = "DELETE FROM public.learn_spaces WHERE owner_id=$1 AND id=$2 RETURNING id"

_NODE = "id,label,sense,gist,aliases,known_state,version,created_at"
_NODES = (
    "SELECT " + _NODE + " FROM public.learn_nodes WHERE owner_id=$1"
    " AND ($2::uuid[] IS NULL OR id=ANY($2::uuid[]))"
    " AND ($3::text IS NULL OR label ILIKE '%' || $3 || '%' ESCAPE '\\'"
    " OR sense ILIKE '%' || $3 || '%' ESCAPE '\\'"
    " OR EXISTS (SELECT 1 FROM unnest(aliases) a WHERE a ILIKE '%' || $3 || '%' ESCAPE '\\'))"
    " ORDER BY created_at, id LIMIT 2000"
)
_NODE_NEW = (
    "INSERT INTO public.learn_nodes(owner_kind,owner_id,id,label,sense,gist,aliases,known_state,"
    "created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$8) RETURNING " + _NODE
)
_NODE_SET = (
    "UPDATE public.learn_nodes SET label=$3,sense=$4,gist=$5,aliases=$6,known_state=$7,"
    "updated_at=$8,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$9 RETURNING " + _NODE
)
_NODE_VERSION = "SELECT version FROM public.learn_nodes WHERE owner_id=$1 AND id=$2"
_NODE_DEL = "DELETE FROM public.learn_nodes WHERE owner_id=$1 AND id=$2 RETURNING id"

_MEMBER = "space_id,node_id,role,state,joined_at"
_MEMBERS = (
    "SELECT " + _MEMBER + " FROM public.learn_memberships WHERE owner_id=$1"
    " AND ($2::uuid IS NULL OR space_id=$2) LIMIT 5000"
)
_MEMBER_SET = (
    "INSERT INTO public.learn_memberships(owner_kind,owner_id,space_id,node_id,role,state,joined_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6) ON CONFLICT (owner_id,owner_kind,space_id,node_id)"
    " DO UPDATE SET role=EXCLUDED.role,state=EXCLUDED.state,joined_at=EXCLUDED.joined_at"
    " RETURNING " + _MEMBER
)
_MEMBER_DEL = (
    "DELETE FROM public.learn_memberships WHERE owner_id=$1 AND space_id=$2 AND node_id=$3"
    " RETURNING node_id"
)

_LINK = (
    "id,src,dst,type,note,reason,confidence,origin,status,verified,evidence,created_by,version,"
    "created_at"
)
_LINKS = (
    "SELECT " + _LINK + " FROM public.learn_links WHERE owner_id=$1 AND status=ANY($2::text[])"
    " AND ($3::uuid[] IS NULL OR src=ANY($3::uuid[]) OR dst=ANY($3::uuid[]))"
    " ORDER BY created_at, id LIMIT 10000"
)
# Resolve ambiguity across the entire owner's graph before checking membership.
# A shared point may be joined in multiple spaces. EXISTS keeps each endpoint once.
_KNOWN_RELATIONS = """
    WITH terms AS MATERIALIZED (
        SELECT n.id, btrim(t.name) AS matched, t.ord
        FROM public.learn_nodes n
        CROSS JOIN LATERAL unnest(array_prepend(n.label, n.aliases))
            WITH ORDINALITY AS t(name, ord)
        WHERE n.owner_id = $1 AND btrim(t.name) <> ''
          AND strpos(lower($2::text), lower(btrim(t.name))) > 0
    ), targets AS (
        SELECT DISTINCT ON (t.id) t.id, t.matched
        FROM terms t
        WHERE NOT EXISTS (
            SELECT 1 FROM terms other
            WHERE other.id <> t.id AND lower(other.matched) = lower(t.matched)
        )
        ORDER BY t.id, char_length(t.matched) DESC, t.ord
    )
    SELECT l.id, src.label AS src, dst.label AS dst, l.type, t.matched,
        projection.id AS memory_id, projection.scope_id, projection.sensitivity
    FROM targets t
    JOIN public.learn_links l ON l.owner_id = $1 AND (l.src = t.id OR l.dst = t.id)
    JOIN public.learn_nodes src ON (src.owner_id, src.owner_kind, src.id) =
        (l.owner_id, l.owner_kind, l.src)
    JOIN public.learn_nodes dst ON (dst.owner_id, dst.owner_kind, dst.id) =
        (l.owner_id, l.owner_kind, l.dst)
    LEFT JOIN LATERAL (
        SELECT m.id, m.scope_id, m.sensitivity FROM public.memory_items m
        WHERE $3::uuid IS NOT NULL AND m.owner_id=$1 AND m.owner_kind='user'
          AND m.kind='knowledge' AND m.provenance->>'source'='learn.node:'||t.id::text
          AND m.status='active' AND public.memory_bot_readable(m,$3,$4::uuid)
        ORDER BY m.id LIMIT 1
    ) projection ON true
    WHERE l.status = 'accepted' AND l.verified AND l.type <> 'undecided'
      AND (CASE WHEN t.id = l.src THEN dst.known_state ELSE src.known_state END) = 'confirmed'
      AND ($3::uuid IS NULL OR (
          NOT src.knowledge_suppressed AND NOT dst.knowledge_suppressed
          AND projection.id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM public.memory_items m WHERE m.owner_id=$1 AND m.owner_kind='user'
                AND m.kind='knowledge' AND m.provenance->>'source'='learn.node:'||
                    (CASE WHEN t.id=l.src THEN l.dst ELSE l.src END)::text
                AND (m.status<>'active' OR NOT public.memory_bot_readable(m,$3,$4))
          )
      ))
      AND EXISTS (
          SELECT 1 FROM public.learn_memberships m
          JOIN public.learn_memberships peer
            ON (peer.owner_id, peer.owner_kind, peer.space_id) =
               (m.owner_id, m.owner_kind, m.space_id)
          WHERE m.owner_id = l.owner_id AND m.owner_kind = l.owner_kind
            AND m.node_id = t.id AND m.state = 'joined' AND ($5::uuid IS NULL OR m.space_id=$5)
            AND peer.node_id = CASE WHEN t.id = l.src THEN l.dst ELSE l.src END
      )
    ORDER BY char_length(t.matched) DESC, l.id, t.id
    LIMIT 50
"""
_LINK_GET = "SELECT " + _LINK + " FROM public.learn_links WHERE owner_id=$1 AND id=$2"
_LINK_NEW = (
    "INSERT INTO public.learn_links(owner_kind,owner_id,id,src,dst,type,note,reason,confidence,"
    "origin,status,verified,evidence,created_by,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$14) RETURNING " + _LINK
)
_LINK_SET = (
    "UPDATE public.learn_links SET src=$3,dst=$4,type=$5,note=$6,reason=$7,confidence=$8,"
    "origin=$9,status=$10,verified=$11,evidence=$12,created_by=$13,updated_at=$14,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$15 RETURNING " + _LINK
)
_LINK_VERSION = "SELECT version FROM public.learn_links WHERE owner_id=$1 AND id=$2"
_LINK_DEL = "DELETE FROM public.learn_links WHERE owner_id=$1 AND id=$2 RETURNING src,dst"

_SETTINGS = (
    "SELECT auto_threshold,auto_types,ask_batch,auto_calibrate,version"
    " FROM public.learn_settings WHERE owner_id=$1"
)
_SETTINGS_NEW = (
    "INSERT INTO public.learn_settings(owner_kind,owner_id,auto_threshold,auto_types,ask_batch,"
    "auto_calibrate,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6)"
    " ON CONFLICT (owner_id,owner_kind) DO NOTHING"
    " RETURNING auto_threshold,auto_types,ask_batch,auto_calibrate,version"
)
_SETTINGS_SET = (
    "UPDATE public.learn_settings SET auto_threshold=$2,auto_types=$3,ask_batch=$4,"
    "auto_calibrate=$5,updated_at=$6,version=version+1 WHERE owner_id=$1 AND version=$7"
    " RETURNING auto_threshold,auto_types,ask_batch,auto_calibrate,version"
)
_SETTINGS_VERSION = "SELECT version FROM public.learn_settings WHERE owner_id=$1"

_SOURCE_META = "id,title,kind,sha256,space_id,status,added_nodes,added_links,created_at,url"
_SOURCES = (
    "SELECT " + _SOURCE_META + ",'' AS text FROM public.learn_sources WHERE owner_id=$1"
    " AND status <> 'removed' AND ($2::uuid IS NULL OR space_id=$2)"
    " ORDER BY created_at DESC, id DESC LIMIT 200"
)
_SOURCE_GET = (
    "SELECT " + _SOURCE_META + ",text FROM public.learn_sources WHERE owner_id=$1 AND id=$2"
    " AND status <> 'removed'"
)
_SOURCE_NEW = (
    "INSERT INTO public.learn_sources(owner_kind,owner_id,id,space_id,kind,title,text,sha256,"
    "status,created_at,updated_at,url) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9,$10)"
    " RETURNING " + _SOURCE_META + ",text"
)
_SOURCE_ADD = (
    "UPDATE public.learn_sources SET"
    " added_nodes=ARRAY(SELECT DISTINCT unnest(added_nodes || $3::uuid[])),"
    " added_links=ARRAY(SELECT DISTINCT unnest(added_links || $4::uuid[])),updated_at=$5"
    " WHERE owner_id=$1 AND id=$2 AND status <> 'removed' RETURNING " + _SOURCE_META + ",text"
)
_SOURCE_MARK = (
    "UPDATE public.learn_sources SET status=$3,updated_at=$4"
    " WHERE owner_id=$1 AND id=$2 AND status <> 'removed' RETURNING " + _SOURCE_META + ",text"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _like(text: str | None) -> str | None:
    if text is None or not text.strip():
        return None
    return text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")[:60]


def _space(row: asyncpg.Record) -> Space:
    return Space(
        row["id"],
        row["title"],
        row["kind"],
        tuple(row["trunk_order"]),
        row["version"],
        row["created_at"],
    )


def _node(row: asyncpg.Record) -> Node:
    return Node(
        row["id"],
        row["label"],
        row["sense"],
        row["gist"],
        tuple(row["aliases"]),
        row["known_state"],
        row["version"],
        row["created_at"],
    )


def _member(row: asyncpg.Record) -> Membership:
    return Membership(row["space_id"], row["node_id"], row["role"], row["state"], row["joined_at"])


def _link(row: asyncpg.Record) -> Link:
    evidence = tuple(
        Evidence(e.get("quote", ""), UUID(e["source_id"]) if e.get("source_id") else None)
        for e in _json(row["evidence"]) or []
    )
    return Link(
        row["id"],
        row["src"],
        row["dst"],
        row["type"],
        row["note"],
        row["reason"],
        round(float(row["confidence"]), 4),
        row["origin"],
        row["status"],
        row["verified"],
        evidence,
        _json(row["created_by"]) or {},
        row["version"],
        row["created_at"],
    )


def _evidence_json(link: Link) -> list[dict[str, Any]]:
    return [
        {"quote": e.quote, **({"source_id": str(e.source_id)} if e.source_id else {})}
        for e in link.evidence
    ]


def _source(row: asyncpg.Record) -> Source:
    return Source(
        row["id"],
        row["title"],
        row["kind"],
        row["text"],
        row["sha256"],
        row["space_id"],
        row["status"],
        tuple(row["added_nodes"]),
        tuple(row["added_links"]),
        row["created_at"],
        row["url"],
    )


def _settings(row: asyncpg.Record) -> Settings:
    return Settings(
        round(float(row["auto_threshold"]), 4),
        tuple(row["auto_types"]),
        row["ask_batch"],
        row["auto_calibrate"],
        row["version"],
    )


async def _conflict(conn: Connection, statement: str, owner: UUID, key: UUID) -> Exception:
    current = await conn.fetchval(statement, owner, key)
    return LearningNotFound() if current is None else LearningConflict(current)


class PostgresLearningStore:
    def __init__(
        self, database: Database, ids: IdSource | None = None, clock: Clock | None = None
    ) -> None:
        self._db = database
        self._clock = clock or SystemClock()
        self._ids = ids or UUID7Source(self._clock)

    @tenant_query
    async def spaces(self, ctx: TenantContext) -> list[Space]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_space(r) for r in await conn.fetch(_SPACES, ctx.user_id)]

    @tenant_query
    async def save_space(
        self,
        ctx: TenantContext,
        space: Space,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Space:
        check_space(space)
        values = (space.title.strip(), space.kind, list(space.trunk_order))
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if expected is None:
                try:
                    row = await conn.fetchrow(_SPACE_NEW, ctx.user_id, space.id, *values, now)
                except asyncpg.UniqueViolationError:
                    raise LearningConflict(1) from None
            else:
                row = await conn.fetchrow(_SPACE_SET, ctx.user_id, space.id, *values, now, expected)
                if row is None:
                    raise await _conflict(conn, _SPACE_VERSION, ctx.user_id, space.id)
        assert row is not None
        return _space(row)

    @tenant_query
    async def delete_space(
        self, ctx: TenantContext, space_id: UUID, *, only_empty: bool = False
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            # Nothing can join the space between the look and the deletion.
            version = await conn.fetchval(_SPACE_LOCK, ctx.user_id, space_id)
            if version is None:
                raise LearningNotFound
            if only_empty and version != 1:
                raise SpaceInUse
            used = _SPACE_USED if only_empty else _SPACE_BOOKS
            if await conn.fetchval(used, ctx.user_id, space_id):
                raise SpaceInUse
            touched = [r["node_id"] for r in await conn.fetch(_SPACE_NODES, ctx.user_id, space_id)]
            if await conn.fetchval(_SPACE_DEL, ctx.user_id, space_id) is None:
                raise LearningNotFound
            await sync_knowledge(conn, ctx, self._ids, self._clock.now(), touched)

    @tenant_query
    async def nodes(
        self, ctx: TenantContext, *, ids: tuple[UUID, ...] | None = None, text: str | None = None
    ) -> list[Node]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _NODES, ctx.user_id, list(ids) if ids is not None else None, _like(text)
            )
        return [_node(r) for r in rows]

    @tenant_query
    async def save_node(
        self, ctx: TenantContext, node: Node, now: datetime, *, expected: int | None = None
    ) -> Node:
        check_node(node)
        values = (
            node.label.strip(),
            node.sense.strip(),
            node.gist.strip(),
            [a.strip() for a in node.aliases],
            node.known_state,
        )
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            try:
                if expected is None:
                    row = await conn.fetchrow(_NODE_NEW, ctx.user_id, node.id, *values, now)
                else:
                    row = await conn.fetchrow(
                        _NODE_SET, ctx.user_id, node.id, *values, now, expected
                    )
                    if row is None:
                        raise await _conflict(conn, _NODE_VERSION, ctx.user_id, node.id)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(expected or 1) from None
            if expected is not None:
                await sync_knowledge(conn, ctx, self._ids, now, [node.id])
        assert row is not None
        return _node(row)

    @tenant_query
    async def delete_node(self, ctx: TenantContext, node_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            touched = await affected_nodes(conn, ctx.user_id, node_id)
            if await conn.fetchval(_NODE_DEL, ctx.user_id, node_id) is None:
                raise LearningNotFound
            await sync_knowledge(conn, ctx, self._ids, self._clock.now(), touched)

    @tenant_query
    async def memberships(
        self, ctx: TenantContext, space_id: UUID | None = None
    ) -> list[Membership]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_member(r) for r in await conn.fetch(_MEMBERS, ctx.user_id, space_id)]

    @tenant_query
    async def set_membership(
        self, ctx: TenantContext, membership: Membership, now: datetime
    ) -> Membership:
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            try:
                row = await conn.fetchrow(
                    _MEMBER_SET,
                    ctx.user_id,
                    membership.space_id,
                    membership.node_id,
                    membership.role,
                    membership.state,
                    now if membership.state == "joined" else None,
                )
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
            touched = await affected_nodes(conn, ctx.user_id, membership.node_id)
            await sync_knowledge(conn, ctx, self._ids, now, touched)
        assert row is not None
        return _member(row)

    @tenant_query
    async def remove_membership(self, ctx: TenantContext, space_id: UUID, node_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            if await conn.fetchval(_MEMBER_DEL, ctx.user_id, space_id, node_id) is None:
                raise LearningNotFound
            touched = await affected_nodes(conn, ctx.user_id, node_id)
            await sync_knowledge(conn, ctx, self._ids, self._clock.now(), touched)

    @tenant_query
    async def links(
        self,
        ctx: TenantContext,
        *,
        statuses: tuple[LinkStatus, ...] = ("accepted",),
        node_ids: tuple[UUID, ...] | None = None,
    ) -> list[Link]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _LINKS,
                ctx.user_id,
                list(statuses),
                list(node_ids) if node_ids is not None else None,
            )
        return [_link(r) for r in rows]

    @tenant_query
    async def known_relations(
        self,
        ctx: TenantContext,
        text: str,
        *,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
        space_id: UUID | None = None,
    ) -> list[KnownRelation]:
        if not text.strip() or "\x00" in text:
            return []
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_KNOWN_RELATIONS, ctx.user_id, text, bot_id, run_id, space_id)
            if bot_id is not None and rows:
                # Several known neighbours may originate from the same projection.
                owner = Owner.user(ctx.user_id)
                await record_reads(
                    self._db,
                    conn,
                    ctx,
                    self._clock.now(),
                    dict.fromkeys(
                        (owner, r["memory_id"], r["scope_id"], r["sensitivity"] == "sensitive")
                        for r in rows
                    ),
                    op="recall",
                    reason="learning_projection",
                    bot_id=bot_id,
                    run_id=run_id,
                )
        return [KnownRelation(r["id"], r["src"], r["dst"], r["type"], r["matched"]) for r in rows]

    @tenant_query
    async def get_link(self, ctx: TenantContext, link_id: UUID) -> Link:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_LINK_GET, ctx.user_id, link_id)
        if row is None:
            raise LearningNotFound
        return _link(row)

    @tenant_query
    async def save_link(
        self, ctx: TenantContext, link: Link, now: datetime, *, expected: int | None = None
    ) -> Link:
        check_link(link)
        values = (
            link.src,
            link.dst,
            link.type,
            link.note.strip(),
            link.reason.strip(),
            link.confidence,
            link.origin,
            link.status,
            link.verified,
            _evidence_json(link),
            dict(link.created_by),
        )
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            touched = [link.src, link.dst]
            if expected is not None:
                old = await conn.fetchrow(_LINK_GET, ctx.user_id, link.id)
                if old is not None:
                    touched.extend([old["src"], old["dst"]])
            try:
                if expected is None:
                    row = await conn.fetchrow(_LINK_NEW, ctx.user_id, link.id, *values, now)
                else:
                    row = await conn.fetchrow(
                        _LINK_SET, ctx.user_id, link.id, *values, now, expected
                    )
                    if row is None:
                        raise await _conflict(conn, _LINK_VERSION, ctx.user_id, link.id)
            except asyncpg.UniqueViolationError:
                raise LearningConflict(expected or 1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
            await sync_knowledge(conn, ctx, self._ids, now, touched)
        assert row is not None
        return _link(row)

    @tenant_query
    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await lock_graph(conn, ctx.user_id)
            old = await conn.fetchrow(_LINK_DEL, ctx.user_id, link_id)
            if old is None:
                raise LearningNotFound
            await sync_knowledge(conn, ctx, self._ids, self._clock.now(), [old["src"], old["dst"]])

    @tenant_query
    async def settings(self, ctx: TenantContext) -> Settings:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SETTINGS, ctx.user_id)
        return _settings(row) if row else Settings()

    @tenant_query
    async def save_settings(
        self, ctx: TenantContext, settings: Settings, now: datetime, *, expected: int
    ) -> Settings:
        check_settings(settings)
        values = (
            settings.auto_threshold,
            list(settings.auto_types),
            settings.ask_batch,
            settings.auto_calibrate,
            now,
        )
        async with self._db.tenant_transaction(ctx) as conn:
            if expected == 0:
                row = await conn.fetchrow(_SETTINGS_NEW, ctx.user_id, *values)
            else:
                row = await conn.fetchrow(_SETTINGS_SET, ctx.user_id, *values, expected)
            if row is None:
                current = await conn.fetchval(_SETTINGS_VERSION, ctx.user_id)
                raise LearningConflict(current or 0)
        return _settings(row)

    @tenant_query
    async def sources(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Source]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_source(r) for r in await conn.fetch(_SOURCES, ctx.user_id, space_id)]

    @tenant_query
    async def get_source(self, ctx: TenantContext, source_id: UUID) -> Source:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SOURCE_GET, ctx.user_id, source_id)
        if row is None:
            raise LearningNotFound
        return _source(row)

    @tenant_query
    async def add_source(self, ctx: TenantContext, source: Source, now: datetime) -> Source:
        check_source(source)
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _SOURCE_NEW,
                    ctx.user_id,
                    source.id,
                    source.space_id,
                    source.kind,
                    source.title.strip(),
                    source.text,
                    source.sha256,
                    source.status,
                    now,
                    source.url,
                )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert row is not None
        return _source(row)

    @tenant_query
    async def record_additions(
        self,
        ctx: TenantContext,
        source_id: UUID,
        nodes: tuple[UUID, ...],
        links: tuple[UUID, ...],
        now: datetime,
    ) -> Source:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _SOURCE_ADD, ctx.user_id, source_id, list(nodes), list(links), now
            )
        if row is None:
            raise LearningNotFound
        return _source(row)

    @tenant_query
    async def mark_source(
        self, ctx: TenantContext, source_id: UUID, status: SourceStatus, now: datetime
    ) -> Source:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SOURCE_MARK, ctx.user_id, source_id, status, now)
        if row is None:
            raise LearningNotFound
        return _source(row)
