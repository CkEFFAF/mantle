"""Owner-only project material snapshots. No project or public SDK links are written."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .learning import _SOURCE_NEW, _source
from .learning_protocol import SOURCE_TEXT_LIMIT, LearningConflict, LearningNotFound, Source
from .learning_research_protocol import (
    CHAPTER_LIMIT,
    LIMIT,
    ChapterRef,
    Kind,
    Material,
    Origin,
    snapshot,
)
from .registry import tenant_query

_PROJECT = """
    SELECT id FROM public.scopes WHERE owner_id=$1 AND owner_kind='user'
    AND id=$2 AND kind='project' AND status='active' FOR SHARE
"""
_SPACE = "SELECT id FROM public.learn_spaces WHERE owner_id=$1 AND id=$2 FOR SHARE"
_DOC = """
    SELECT 'doc' AS kind,d.id AS key,d.scope_id AS project_id,i.name AS title,d.revision,
           d.bot_onboarding AS onboarding,i.current_version_id AS snapshot_version_id
"""
_DOC_FROM = """
    FROM public.research_docs d JOIN public.library_items i
        ON i.owner_id=d.owner_id AND i.scope_id=d.scope_id AND i.id=d.entry_id
    JOIN public.file_versions v
        ON v.owner_id=i.owner_id AND v.item_id=i.id AND v.id=i.current_version_id
    JOIN public.blobs b ON b.owner_id=v.owner_id AND b.sha256=v.blob_sha256
    LEFT JOIN public.documents live ON live.owner_id=i.owner_id AND live.id=i.id
    WHERE d.owner_id=$1 AND d.kind='domain' AND d.bot_onboarding
        AND i.kind='file' AND i.deleted_at IS NULL AND NOT b.encrypted
        AND b.extracted_text IS NOT NULL AND b.refcount>0
        AND b.media_type='text/plain' AND b.size<=1048576
        AND (live.id IS NULL OR (live.format='markdown' AND live.snapshot_seq=live.seq
            AND live.snapshot_version_id=i.current_version_id))
"""
# Yjs edits can advance seq without modifying the library item. Import locks
# the document too, then rechecks the snapshot without reading its draft.
_LIVE_DOCUMENT = """
    SELECT format='markdown' AND snapshot_seq=seq AND snapshot_version_id=$3
    FROM public.documents WHERE owner_id=$1 AND id=$2 FOR SHARE
"""
_FINDING = """
    SELECT 'finding' AS kind,f.id AS key,f.scope_id AS project_id,f.title,f.version AS revision,
           false AS onboarding,NULL::uuid AS snapshot_version_id
"""
_FINDING_FROM = """
    FROM public.research_findings f WHERE f.owner_id=$1 AND f.status IN ('verified','resolved')
"""
_ELIGIBLE = (
    _DOC
    + _DOC_FROM
    + " AND b.extracted_text ~ '[^[:space:]]' AND char_length(b.extracted_text)<=$3"
    " UNION ALL " + _FINDING + _FINDING_FROM + " AND f.body ~ '[^[:space:]]'"
)
_MATERIALS = (
    "SELECT * FROM (" + _ELIGIBLE + ") m WHERE project_id=$2"
    " AND char_length(btrim(title)) BETWEEN 1 AND 200"
    ' ORDER BY onboarding DESC,title COLLATE "C",key LIMIT $4'
)
_READ = {
    "doc": _DOC
    + ", b.extracted_text AS text, i.id AS entry_id "
    + _DOC_FROM
    + " AND d.scope_id=$2 AND d.id=$3 FOR SHARE OF d,i,b",
    "finding": _FINDING
    + ", f.body AS text "
    + _FINDING_FROM
    + " AND f.scope_id=$2 AND f.id=$3 FOR SHARE OF f",
}
_SAVE = """
    INSERT INTO public.learn_research_origins(
        owner_kind,owner_id,source_id,project_id,kind,object_id,revision,snapshot_version_id,
        doc_id,finding_id
    ) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9)
"""
_ORIGINS = (
    "WITH eligible AS ("
    + _ELIGIBLE
    + """
    )
    SELECT o.source_id,o.project_id,o.kind,o.object_id,o.revision,
        m.revision AS current_revision,
        (m.revision IS NOT NULL AND (o.revision<>m.revision
            OR o.snapshot_version_id IS DISTINCT FROM m.snapshot_version_id)) AS updated
    FROM public.learn_research_origins o
    JOIN public.learn_sources s ON s.owner_id=o.owner_id AND s.id=o.source_id
    LEFT JOIN public.scopes p ON p.owner_id=o.owner_id AND p.id=o.project_id
        AND p.kind='project' AND p.status='active'
    LEFT JOIN eligible m ON m.project_id=p.id AND m.kind=o.kind
        AND m.key=coalesce(o.doc_id,o.finding_id)
    WHERE o.owner_id=$1 AND s.space_id=$2 AND s.status<>'removed'
    ORDER BY s.created_at DESC,s.id DESC LIMIT $4
    """
)


# Keep the eligible object even if it has no chapters, so a missing or revoked
# object never returns the same result as an accessible, uncited one. Compare
# every finalized section in index order, ignoring unrelated read metadata.
_CHAPTERS = (
    "WITH eligible AS ("
    + _ELIGIBLE
    + """
    )
    SELECT refs.* FROM eligible m
    LEFT JOIN LATERAL (
        SELECT DISTINCT ON (b.created_at,b.id,c.idx)
            b.id AS book_id,b.title AS book_title,c.id AS chapter_id,c.idx AS chapter_idx,
            c.title AS chapter_title,s.id AS source_id,o.revision,b.created_at
        FROM public.learn_research_origins o
        JOIN public.learn_sources s ON s.owner_id=o.owner_id AND s.id=o.source_id
            AND s.kind='research' AND s.status<>'removed'
        JOIN public.learn_books b ON b.owner_id=s.owner_id AND b.space_id=s.space_id
            AND b.status<>'archived'
        JOIN public.learn_chapters c ON c.owner_id=b.owner_id AND c.book_id=b.id
            AND c.status='final'
        WHERE o.owner_id=$1 AND o.project_id=m.project_id AND o.kind=m.kind
          AND o.object_id=m.key AND coalesce(o.doc_id,o.finding_id)=m.key
          AND (
              SELECT bool_or(jsonb_path_exists(
                  sec.blocks,
                  '$[*] ? (@.t == "p").s[*].cite ? (
                     (@.kind == "source" || @.kind == "research")
                     && @.source_id.type() == "string" && @.source_id == $sid
                  )',
                  jsonb_build_object('sid',s.id)
              )) AND jsonb_agg(jsonb_build_array(sec.id,sec.revision) ORDER BY sec.idx) = (
                  SELECT jsonb_agg(jsonb_build_array(ref->'id',ref->'revision') ORDER BY pos)
                  FROM jsonb_array_elements(CASE
                      WHEN jsonb_typeof(c.finalized_snapshot->'sections')='array'
                      THEN c.finalized_snapshot->'sections' ELSE '[]'::jsonb END)
                      WITH ORDINALITY AS snapshot(ref,pos)
              )
              FROM public.learn_sections sec
              WHERE sec.owner_id=c.owner_id AND sec.chapter_id=c.id
          )
        ORDER BY b.created_at DESC,b.id DESC,c.idx,s.created_at DESC,s.id DESC
        LIMIT $6
    ) refs ON true
    WHERE m.project_id=$2 AND m.kind=$4 AND m.key=$5
    ORDER BY refs.created_at DESC,refs.book_id DESC,refs.chapter_idx
    """
)


def _material(row: asyncpg.Record) -> Material:
    return Material(
        row["kind"],
        row["key"],
        row["title"],
        row["revision"],
        row["onboarding"],
        row["snapshot_version_id"],
    )


class PostgresLearningResearchStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def materials(self, ctx: TenantContext, project_id: str) -> list[Material]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_PROJECT, ctx.user_id, project_id) is None:
                raise LearningNotFound
            rows = await conn.fetch(_MATERIALS, ctx.user_id, project_id, SOURCE_TEXT_LIMIT, LIMIT)
        return [_material(row) for row in rows]

    @tenant_query
    async def chapters(
        self, ctx: TenantContext, project_id: str, kind: Kind, key: UUID
    ) -> list[ChapterRef]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_PROJECT, ctx.user_id, project_id) is None:
                raise LearningNotFound
            rows = await conn.fetch(
                _CHAPTERS, ctx.user_id, project_id, SOURCE_TEXT_LIMIT, kind, key, CHAPTER_LIMIT
            )
        if not rows:
            raise LearningNotFound
        return [
            ChapterRef(
                r["book_id"],
                r["book_title"],
                r["chapter_id"],
                r["chapter_idx"],
                r["chapter_title"],
                r["source_id"],
                r["revision"],
            )
            for r in rows
            if r["chapter_id"] is not None
        ]

    @tenant_query
    async def import_source(
        self,
        ctx: TenantContext,
        project_id: str,
        kind: Kind,
        key: UUID,
        revision: int,
        space_id: UUID,
        source_id: UUID,
        now: datetime,
        *,
        snapshot_version_id: UUID | None = None,
    ) -> Source:
        async with self._db.tenant_transaction(ctx) as conn:
            if kind not in _READ or await conn.fetchval(_PROJECT, ctx.user_id, project_id) is None:
                raise LearningNotFound
            if await conn.fetchval(_SPACE, ctx.user_id, space_id) is None:
                raise LearningNotFound
            row = await conn.fetchrow(_READ[kind], ctx.user_id, project_id, key)
            if row is None:
                raise LearningNotFound
            if kind == "doc":
                valid = await conn.fetchval(
                    _LIVE_DOCUMENT, ctx.user_id, row["entry_id"], row["snapshot_version_id"]
                )
                if valid is False:
                    raise LearningNotFound
            source = snapshot(
                _material(row), row["text"], revision, snapshot_version_id, space_id, source_id
            )
            try:
                made = await conn.fetchrow(
                    _SOURCE_NEW,
                    ctx.user_id,
                    source_id,
                    space_id,
                    source.kind,
                    source.title,
                    source.text,
                    source.sha256,
                    source.status,
                    now,
                    source.url,
                )
                await conn.execute(
                    _SAVE,
                    ctx.user_id,
                    source_id,
                    project_id,
                    kind,
                    key,
                    revision,
                    snapshot_version_id,
                    key if kind == "doc" else None,
                    key if kind == "finding" else None,
                )
            except asyncpg.UniqueViolationError:
                raise LearningConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise LearningNotFound from None
        assert made is not None
        return _source(made)

    @tenant_query
    async def origins(self, ctx: TenantContext, space_id: UUID) -> list[Origin]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_SPACE, ctx.user_id, space_id) is None:
                raise LearningNotFound
            rows = await conn.fetch(_ORIGINS, ctx.user_id, space_id, SOURCE_TEXT_LIMIT, LIMIT)
        return [
            Origin(
                r["source_id"],
                r["project_id"],
                r["kind"],
                r["object_id"],
                r["revision"],
                r["current_revision"],
                r["updated"],
            )
            for r in rows
        ]
