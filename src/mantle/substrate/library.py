"""PostgreSQL library metadata. Content moves outside the publish transaction."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .actions import record_action
from .database import Connection, Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .events_protocol import EventDraft
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .library_protocol import (
    Blob,
    CatalogFile,
    Comment,
    Conflict,
    Document,
    DocumentFormat,
    Duplicate,
    FileCatalog,
    FileFilter,
    FileVersion,
    Item,
    LibraryUnit,
    Missing,
    OfficeHandle,
    OfficeLock,
    OfficePreview,
    Upload,
    revision_job,
)
from .protocol import UnitOfWork
from .registry import tenant_query

# Resolve live paths from roots so deleted subtrees and broken parent chains cannot leak.
# One owner and scope qualify both sides of each attachment. Never return message contents.
_CATALOG = """
    WITH RECURSIVE tree AS (
        SELECT i.id,i.scope_id,i.name::text AS path,i.kind,i.current_version_id,i.updated_at,
               i.provenance->>'ref' AS ref
        FROM public.library_items i JOIN public.scopes s ON s.id=i.scope_id AND s.owner_id=i.owner_id
        WHERE i.owner_kind='user' AND i.owner_id=$1 AND s.owner_kind='user'
          AND s.kind IN ('user','project','agent') AND s.status='active'
          AND (s.id=$2 OR starts_with(s.id,$2 || '/'))
          AND i.parent_id IS NULL AND i.deleted_at IS NULL
        UNION ALL
        SELECT i.id,i.scope_id,t.path || ' / ' || i.name,i.kind,i.current_version_id,i.updated_at,
               i.provenance->>'ref'
        FROM tree t JOIN public.library_items i ON i.parent_id=t.id AND i.scope_id=t.scope_id
        WHERE t.kind='folder' AND i.owner_kind='user' AND i.owner_id=$1 AND i.deleted_at IS NULL
    ), attached AS (
        SELECT c.scope_id, block->>'library_item_id' AS item, count(DISTINCT c.id) AS total
        FROM public.conversations c JOIN public.messages m
          ON m.owner_id=c.owner_id AND m.conversation_id=c.id
        CROSS JOIN LATERAL jsonb_array_elements(m.content) block
        WHERE c.owner_kind='user' AND c.owner_id=$1 AND m.owner_kind='user'
          AND (c.scope_id=$2 OR starts_with(c.scope_id,$2 || '/'))
          AND c.archived_at IS NULL AND c.kind<>'quick' AND m.status='complete'
          AND m.content @> '[{"type":"attachment"}]'::jsonb AND block->>'type'='attachment'
        GROUP BY 1,2
    ), files AS (
        SELECT t.id,t.scope_id,t.path,v.id AS version_id,t.updated_at,b.size,b.cached,b.sha256,
               coalesce(t.ref='library:' || t.id::text AND v.author->>'kind'='user'
                    AND v.author->>'id'=$1::uuid::text AND v.author->>'via'='session',false) AS uploaded,
               coalesce(a.total,0) AS conversation_count
        FROM tree t JOIN public.file_versions v
          ON v.item_id=t.id AND v.id=t.current_version_id AND v.owner_id=$1
        JOIN public.blobs b ON b.owner_id=v.owner_id AND b.sha256=v.blob_sha256
        LEFT JOIN attached a ON a.scope_id=t.scope_id AND a.item=t.id::text
        WHERE t.kind='file'
    ), totals AS (
        SELECT count(*) AS files, coalesce(sum(size),0)::bigint AS bytes,
               count(*) FILTER (WHERE conversation_count>0) AS attachments FROM files
    )
    SELECT totals.*,page.* FROM totals LEFT JOIN (
        SELECT f.*,ARRAY(SELECT c.device_id FROM public.blob_copies c JOIN public.devices d
                           ON d.id=c.device_id AND d.owner_id=c.owner_id
                         WHERE c.owner_id=$1 AND c.sha256=f.sha256 AND d.revoked_at IS NULL
                         ORDER BY c.device_id) AS devices
        FROM files f WHERE ($3::uuid IS NULL OR id<$3)
          AND ($4='all' OR ($4='up' AND uploaded) OR ($4='chat' AND conversation_count>0))
          AND ($6::text='' OR strpos(lower(path),lower($6))>0)
        ORDER BY id DESC LIMIT $5
    ) page ON true ORDER BY page.id DESC
"""
_LIST = """
    SELECT i.* FROM public.library_items i
    WHERE i.owner_id=$1 AND i.scope_id=$2 AND ($3::uuid IS NULL OR i.id>$3)
      AND ((NOT $4::boolean AND i.deleted_at IS NULL AND i.parent_id IS NOT DISTINCT FROM $5::uuid)
        OR ($4 AND i.trash_root=i.id))
      AND ($6::text='' OR strpos(lower(i.name),lower($6))>0 OR EXISTS(
          SELECT 1 FROM public.file_versions v JOIN public.blobs b
            ON b.owner_id=v.owner_id AND b.sha256=v.blob_sha256
          WHERE v.owner_id=i.owner_id AND v.item_id=i.id AND v.id=i.current_version_id
            AND strpos(lower(b.extracted_text),lower($6))>0))
    ORDER BY i.id LIMIT $7
"""
_INSERT = """
    INSERT INTO public.library_items
    (owner_kind,owner_id,id,scope_id,parent_id,name,kind,url,current_version_id,tags,trust,
      provenance,version,created_at,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,1,$12,$12)
"""
_UPDATE = """
    UPDATE public.library_items SET parent_id=$3,name=$4,tags=$5,current_version_id=$6,
        version=version+1,updated_at=$7,deleted_at=$8,trash_root=$9
    WHERE owner_id=$1 AND id=$2 AND version=$10 RETURNING id
"""
_TRASH = """
    WITH RECURSIVE children(id) AS (
        SELECT id FROM public.library_items WHERE owner_id=$1 AND parent_id=$2 AND deleted_at IS NULL
        UNION
        SELECT i.id FROM public.library_items i JOIN children c ON i.parent_id=c.id
        WHERE i.owner_id=$1 AND i.deleted_at IS NULL
    )
    UPDATE public.library_items SET trash_root=$2,deleted_at=$3,updated_at=$3,version=version+1
      WHERE owner_id=$1 AND id IN (SELECT id FROM children)
"""
_RESTORE = """
    UPDATE public.library_items SET trash_root=NULL,deleted_at=NULL,updated_at=$3,version=version+1
      WHERE owner_id=$1 AND trash_root=$2 AND id<>$2
"""
_VERSIONS = """
    SELECT v.id,v.item_id,v.blob_sha256,v.author,v.message,v.created_at,b.size,b.media_type
    FROM public.file_versions v JOIN public.blobs b
      ON v.owner_id=b.owner_id AND v.blob_sha256=b.sha256
    WHERE v.owner_id=$1 AND v.item_id=$2 AND ($3::uuid IS NULL OR v.id<$3)
      AND ($4::uuid IS NULL OR v.id=$4)
    ORDER BY v.id DESC LIMIT $5
"""
_MANIFEST = """
    INSERT INTO public.upload_sessions
      (owner_kind,owner_id,id,scope_id,parent_id,name,size,part_size,expected_sha256,received,
       item_id,expected_version,expires_at,prepared_sha256,completed_id)
    VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
    ON CONFLICT (owner_id,id) DO UPDATE SET
      received=EXCLUDED.received,prepared_sha256=EXCLUDED.prepared_sha256,
      completed_id=EXCLUDED.completed_id,expires_at=EXCLUDED.expires_at
"""
_PURGE = """
    WITH doomed AS (
        SELECT id FROM public.library_items WHERE owner_id=$1 AND deleted_at<=$2
    ), refs AS (
        SELECT blob_sha256 FROM public.file_versions
        WHERE owner_id=$1 AND item_id IN (SELECT id FROM doomed)
        UNION ALL
        SELECT pdf_sha FROM public.office_previews WHERE owner_id=$1 AND pdf_sha IS NOT NULL
            AND item_id IN (SELECT id FROM doomed)
    ), counts AS (
        SELECT blob_sha256,count(*) AS n FROM refs GROUP BY blob_sha256
    ), adjusted AS (
        UPDATE public.blobs b SET refcount=b.refcount-c.n,
          zero_since=CASE WHEN b.refcount=c.n THEN $3::timestamptz ELSE NULL END
        FROM counts c WHERE b.owner_id=$1 AND b.sha256=c.blob_sha256
    ), removed AS (
        DELETE FROM public.library_items WHERE owner_id=$1 AND id IN (SELECT id FROM doomed) RETURNING id
    )
    SELECT count(*) FROM removed
"""


def _comment(row: asyncpg.Record) -> Comment:
    data = dict(row)
    del data["owner_id"], data["owner_kind"]
    return Comment(**data)


def _item(row: asyncpg.Record) -> Item:
    data = dict(row)
    del data["owner_id"], data["owner_kind"]
    data["tags"] = tuple(data["tags"])
    return Item(**data)


class PostgresLibraryStore:
    def __init__(self, db: Database, clock: Clock) -> None:
        self.db = db
        self.clock = clock
        self.events = PostgresEventLog(db, clock)
        self.queue = PostgresJobQueue(db)

    @tenant_query
    @asynccontextmanager
    async def transaction(
        self, ctx: TenantContext, *, write: bool = False, work: UnitOfWork | None = None
    ) -> AsyncIterator[LibraryUnit]:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            if write:
                await conn.fetchval(
                    "SELECT pg_advisory_xact_lock(hashtextextended('library:' || $1::text,0))",
                    str(ctx.user_id),
                )
            try:
                yield PostgresLibraryUnit(self, conn, unit, ctx)
            except asyncpg.UniqueViolationError:
                raise Duplicate from None
            except asyncpg.ForeignKeyViolationError:
                raise Conflict from None


class PostgresLibraryUnit:
    def __init__(
        self,
        store: PostgresLibraryStore,
        conn: Connection,
        unit: DatabaseUnitOfWork,
        ctx: TenantContext,
    ) -> None:
        self.store = store
        self.conn = conn
        self.work = unit
        self.ctx = ctx
        self.user = ctx.user_id

    @tenant_query
    async def office_lock(self, key: UUID) -> OfficeLock | None:
        record = await self.conn.fetchrow(
            "SELECT value,until FROM public.office_locks WHERE owner_id=$1 AND item_id=$2",
            self.user,
            key,
        )
        return OfficeLock(**dict(record)) if record else None

    @tenant_query
    async def set_office_lock(self, key: UUID, row: OfficeLock | None) -> None:
        if not row:
            await self.conn.execute(
                "DELETE FROM public.office_locks WHERE owner_id=$1 AND item_id=$2", self.user, key
            )
            return
        await self.conn.execute(
            """
            INSERT INTO public.office_locks(owner_kind,owner_id,item_id,value,until)
            VALUES ('user',$1,$2,$3,$4)
            ON CONFLICT (owner_id,item_id) DO UPDATE SET value=excluded.value,until=excluded.until
        """,
            self.user,
            key,
            row.value,
            row.until,
        )

    @tenant_query
    async def office_locked(self, key: UUID, now: datetime) -> bool:
        return bool(
            await self.conn.fetchval(
                """
            WITH RECURSIVE ancestors(id) AS (
                SELECT item_id FROM public.office_locks WHERE owner_id=$1 AND until>$3
                UNION
                SELECT i.parent_id FROM public.library_items i JOIN ancestors a ON a.id=i.id
                  WHERE i.owner_id=$1 AND i.parent_id IS NOT NULL
            )
            SELECT EXISTS(SELECT 1 FROM ancestors WHERE id=$2)
        """,
                self.user,
                key,
                now,
            )
        )

    @tenant_query
    async def office_handle(self, key: UUID) -> OfficeHandle:
        record = await self.conn.fetchrow(
            """
            SELECT id,item_id,version_id,expires_at FROM public.office_handles
            WHERE owner_id=$1 AND id=$2
        """,
            self.user,
            key,
        )
        if not record:
            raise Missing
        return OfficeHandle(**dict(record))

    @tenant_query
    async def save_office_handle(self, row: OfficeHandle, now: datetime) -> None:
        if row.expires_at <= now:
            raise Missing
        await self.conn.execute(
            "DELETE FROM public.office_handles WHERE owner_id=$1 AND expires_at<=$2", self.user, now
        )
        updated = await self.conn.fetchval(
            """
            INSERT INTO public.office_handles(owner_kind,owner_id,id,item_id,version_id,expires_at)
            VALUES ('user',$1,$2,$3,$4,$5)
            ON CONFLICT (owner_id,id) DO UPDATE SET version_id=excluded.version_id
              WHERE office_handles.item_id=excluded.item_id AND office_handles.expires_at=excluded.expires_at
            RETURNING id
        """,
            self.user,
            row.id,
            row.item_id,
            row.version_id,
            row.expires_at,
        )
        if not updated:
            raise Conflict

    @tenant_query
    async def office_preview(self, key: UUID, version: UUID) -> OfficePreview | None:
        record = await self.conn.fetchrow(
            """
            SELECT item_id,version_id,attempt,state,updated_at,pdf_sha FROM public.office_previews
            WHERE owner_id=$1 AND item_id=$2 AND version_id=$3
        """,
            self.user,
            key,
            version,
        )
        return OfficePreview(**dict(record)) if record else None

    @tenant_query
    async def save_office_preview(self, row: OfficePreview) -> None:
        changed = await self.conn.fetchval(
            """
            INSERT INTO public.office_previews(owner_kind,owner_id,item_id,version_id,attempt,state,updated_at,pdf_sha)
            VALUES ('user',$1,$2,$3,$4,$5,$6,$7)
            ON CONFLICT (owner_id,item_id,version_id) DO UPDATE SET attempt=excluded.attempt,
                state=excluded.state, updated_at=excluded.updated_at, pdf_sha=excluded.pdf_sha
              WHERE office_previews.state<>'ready' AND (excluded.state='pending' OR
                (office_previews.attempt=excluded.attempt AND office_previews.state='pending'))
            RETURNING attempt
        """,
            self.user,
            row.item_id,
            row.version_id,
            row.attempt,
            row.state,
            row.updated_at,
            row.pdf_sha,
        )
        if not changed:
            raise Conflict
        if row.pdf_sha:
            await self.conn.execute(
                """
                UPDATE public.blobs SET refcount=refcount+1,zero_since=NULL WHERE owner_id=$1 AND sha256=$2
            """,
                self.user,
                row.pdf_sha,
            )

    @tenant_query
    async def comment(self, key: UUID) -> Comment:
        data = await self.conn.fetchrow(
            "SELECT * FROM public.comments WHERE owner_id=$1 AND id=$2", self.user, key
        )
        if data is None:
            raise Missing
        return _comment(data)

    @tenant_query
    async def comments(self, target: str, after: UUID | None, limit: int) -> list[Comment]:
        rows = await self.conn.fetch(
            """SELECT * FROM public.comments WHERE owner_id=$1 AND target_key=$2
               AND ($3::uuid IS NULL OR id>$3) ORDER BY id LIMIT $4""",
            self.user,
            target,
            after,
            limit,
        )
        return [_comment(row) for row in rows]

    @tenant_query
    async def save_comment(self, row: Comment, event: EventDraft) -> None:
        if row.version == 1:
            if row.author_kind == "user" and row.author_id != self.user:
                raise Conflict
            await self.conn.execute(
                """INSERT INTO public.comments (owner_kind,owner_id,id,target_key,item_id,target,anchor,
                   thread_root,author_kind,author_id,body,kind,suggestion,status,trust,version,created_at,updated_at,bot_status)
                   VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'untrusted',1,$14,$15,$16)""",
                self.user,
                row.id,
                row.target_key,
                row.item_id,
                row.target,
                row.anchor,
                row.thread_root,
                row.author_kind,
                row.author_id,
                row.body,
                row.kind,
                row.suggestion,
                row.status,
                row.created_at,
                row.updated_at,
                row.bot_status,
            )
        else:
            updated = await self.conn.fetchval(
                """UPDATE public.comments SET body=$4, suggestion=$5, status=$6, version=$7, updated_at=$8,
                   bot_status=CASE WHEN bot_status='pending' THEN 'cancelled' ELSE bot_status END
                   WHERE owner_id=$1 AND id=$2 AND target_key=$3 AND version=$7::integer-1 RETURNING id""",
                self.user,
                row.id,
                row.target_key,
                row.body,
                row.suggestion,
                row.status,
                row.version,
                row.updated_at,
            )
            if updated is None:
                raise Conflict
        await self.store.events.append(self.ctx, event, uow=self.work)

    @tenant_query
    async def finish_comment_bot(self, key: UUID, replied: bool) -> None:
        await self.conn.execute(
            """UPDATE public.comments SET bot_status=$3 WHERE owner_id=$1 AND id=$2
               AND thread_root IS NULL AND bot_status='pending'""",
            self.user,
            key,
            "replied" if replied else "cancelled",
        )

    @tenant_query
    async def reserve_device_acceptance(self, row: Comment) -> None:
        # This internal intent survives a lost device reply or a rollback of the
        # final receipt. Do not advance the user-visible version until completion.
        saved = await self.conn.fetchval(
            """UPDATE public.comments SET suggestion=$5
               WHERE owner_id=$1 AND id=$2 AND target_key=$3 AND version=$4 AND status='open'
                 AND item_id IS NULL AND kind='suggestion' AND (NOT (suggestion ? 'transfer')
                     OR suggestion->>'transfer'=$5::jsonb->>'transfer')
               RETURNING id""",
            self.user,
            row.id,
            row.target_key,
            row.version,
            row.suggestion,
        )
        if saved is None:
            raise Conflict

    @tenant_query
    async def pending_device_acceptance(self, root: UUID) -> UUID | None:
        pending: UUID | None = await self.conn.fetchval(
            """SELECT id FROM public.comments
               WHERE owner_id=$1 AND (id=$2 OR thread_root=$2)
                 AND item_id IS NULL AND status='open' AND suggestion ? 'transfer' LIMIT 1""",
            self.user,
            root,
        )
        return pending

    @tenant_query
    async def delete_comment(self, row: Comment, event: EventDraft) -> None:
        deleted = await self.conn.fetchval(
            """DELETE FROM public.comments WHERE owner_id=$1 AND id=$2 AND version=$3 RETURNING id""",
            self.user,
            row.id,
            row.version,
        )
        if deleted is None:
            raise Conflict
        await self.store.events.append(self.ctx, event, uow=self.work)

    @tenant_query
    async def document(self, key: UUID, *, include_trashed: bool = False) -> Document:
        row = await self.conn.fetchrow(
            """
            SELECT d.id,d.format,d.ydoc_state,d.state_vector,d.seq,d.compacted,d.snapshot_seq,
              d.snapshot_version_id,d.updated_at,
              ARRAY(SELECT u."update" FROM public.document_updates u
                    WHERE u.owner_id=d.owner_id AND u.document_id=d.id
                        AND u.seq>d.compacted ORDER BY u.seq) AS pending
            FROM public.documents d JOIN public.library_items i
              ON (i.owner_id,i.id)=(d.owner_id,d.library_item_id)
            WHERE d.owner_id=$1 AND d.id=$2 AND ($3::boolean OR i.deleted_at IS NULL)
        """,
            self.user,
            key,
            include_trashed,
        )
        if row is None:
            raise Missing
        data = dict(row)
        data["pending"] = tuple(data["pending"])
        return Document(**data)

    @tenant_query
    async def documents(
        self, scope: str, after: UUID | None, limit: int
    ) -> list[tuple[Item, DocumentFormat]]:
        rows = await self.conn.fetch(
            """
            SELECT i.*,d.format FROM public.library_items i JOIN public.documents d
              ON (d.owner_id,d.library_item_id)=(i.owner_id,i.id)
            WHERE i.owner_id=$1 AND i.scope_id=$2 AND i.deleted_at IS NULL
              AND ($3::uuid IS NULL OR i.id>$3) ORDER BY i.id LIMIT $4
        """,
            self.user,
            scope,
            after,
            limit,
        )
        result: list[tuple[Item, DocumentFormat]] = []
        for row in rows:
            values = dict(row)
            kind = values.pop("format")
            del values["owner_id"], values["owner_kind"]
            values["tags"] = tuple(values["tags"])
            result.append((Item(**values), kind))
        return result

    @tenant_query
    async def save_document(
        self, row: Document, delta: bytes | None, event: EventDraft | None
    ) -> None:
        # The same owner lock guards the journal, snapshots, and the library version.
        attached = False
        if row.seq == 0:
            await self.conn.execute(
                """
                INSERT INTO public.documents (owner_kind,owner_id,id,library_item_id,format,ydoc_state,
                  state_vector,seq,compacted,snapshot_seq,snapshot_version_id,updated_at)
                VALUES ('user',$1,$2,$2,$3,$4,$5,0,0,0,$6,$7)
            """,
                self.user,
                row.id,
                row.format,
                row.ydoc_state,
                row.state_vector,
                row.snapshot_version_id,
                row.updated_at,
            )
        else:
            attached = await self.conn.fetchval(
                """
                UPDATE public.documents SET seq=$3,compacted=$4,snapshot_seq=$5,snapshot_version_id=$6,
                    updated_at=$7,ydoc_state=$8,state_vector=$9
                WHERE owner_id=$1 AND id=$2 AND seq=$10 AND compacted<=$4 AND snapshot_seq<=$5
                RETURNING EXISTS (
                    SELECT 1 FROM public.research_docs WHERE owner_id=$1 AND entry_id=$2
                )
            """,
                self.user,
                row.id,
                row.seq,
                row.compacted,
                row.snapshot_seq,
                row.snapshot_version_id,
                row.updated_at,
                row.ydoc_state,
                row.state_vector,
                row.seq - int(delta is not None),
            )
            if attached is None:
                raise Conflict
        if delta is not None:
            if attached:
                await self.enqueue(revision_job(self.user, row), row.updated_at)
            await self.conn.execute(
                """
                INSERT INTO public.document_updates(owner_kind,owner_id,document_id,seq,"update",author,created_at)
                VALUES ('user',$1,$2,$3,$4,$5,$6)
            """,
                self.user,
                row.id,
                row.seq,
                delta,
                {"kind": "user", "id": str(self.user)},
                row.updated_at,
            )
        if row.seq and row.seq == row.compacted:
            await self.conn.execute(
                """
                DELETE FROM public.document_updates WHERE owner_id=$1 AND document_id=$2 AND seq<=$3
            """,
                self.user,
                row.id,
                row.compacted,
            )
        if event:
            await self.store.events.append(self.ctx, event, uow=self.work)

    @tenant_query
    async def scope(self, scope: str) -> None:
        if scope == f"user:{self.user}":
            # A new account can enter through a library link before opening the scope browser.
            await self.conn.execute(
                """
                INSERT INTO public.scopes (id,owner_kind,owner_id,kind,created_at,updated_at)
                VALUES ($1,'user',$2,'user',$3,$3) ON CONFLICT (id) DO NOTHING
            """,
                scope,
                self.user,
                self.store.clock.now(),
            )
        found = await self.conn.fetchval(
            """
            SELECT id FROM public.scopes WHERE owner_kind='user' AND owner_id=$1
              AND id=$2 AND status='active' AND kind IN ('user','project','agent') FOR SHARE
        """,
            self.user,
            scope,
        )
        if found is None:
            raise Missing

    @tenant_query
    async def catalog(
        self, root: str, source: FileFilter, after: UUID | None, limit: int, search: str = ""
    ) -> FileCatalog:
        rows = await self.conn.fetch(_CATALOG, self.user, root, after, source, limit, search)
        items = [
            CatalogFile(
                row["id"],
                row["scope_id"],
                row["path"],
                row["version_id"],
                row["updated_at"],
                row["size"],
                row["uploaded"],
                row["conversation_count"],
                row["cached"],
                list(row["devices"]),
            )
            for row in rows
            if row["id"] is not None
        ]
        return FileCatalog(rows[0]["files"], rows[0]["bytes"], rows[0]["attachments"], items)

    @tenant_query
    async def items(
        self,
        scope: str,
        parent: UUID | None,
        trash: bool,
        after: UUID | None,
        limit: int,
        search: str,
    ) -> list[Item]:
        return [
            _item(r)
            for r in await self.conn.fetch(
                _LIST, self.user, scope, after, trash, parent, search, limit
            )
        ]

    @tenant_query
    async def item(self, key: UUID) -> Item:
        row = await self.conn.fetchrow(
            "SELECT * FROM public.library_items WHERE owner_id=$1 AND id=$2", self.user, key
        )
        if row is None:
            raise Missing
        return _item(row)

    @tenant_query
    async def save(self, row: Item, event: EventDraft) -> None:
        if row.version == 1:
            await self.conn.execute(
                _INSERT,
                self.user,
                row.id,
                row.scope_id,
                row.parent_id,
                row.name,
                row.kind,
                row.url,
                row.current_version_id,
                row.tags,
                row.trust,
                row.provenance,
                row.created_at,
            )
        else:
            previous = None
            if (
                self.store.db.action_ids is not None
                and row.current_version_id is not None
                and row.provenance.get("ref") != f"document:{row.id}"
            ):
                previous = await self.conn.fetchval(
                    "SELECT current_version_id FROM public.library_items WHERE owner_id=$1 AND id=$2",
                    self.user,
                    row.id,
                )
            updated = await self.conn.fetchval(
                _UPDATE,
                self.user,
                row.id,
                row.parent_id,
                row.name,
                row.tags,
                row.current_version_id,
                row.updated_at,
                row.deleted_at,
                row.trash_root,
                row.version - 1,
            )
            if updated is None:
                raise Conflict
            if previous is not None and previous != row.current_version_id:
                await record_action(
                    self.store.db,
                    self.conn,
                    self.ctx,
                    "file.write",
                    row.id,
                    row.scope_id,
                    row.updated_at,
                    before=row.version - 1,
                    after=row.version,
                    inverse={"revision": str(previous)},
                )
            if row.kind == "folder":
                if row.deleted_at is not None:
                    await self.conn.execute(_TRASH, self.user, row.id, row.updated_at)
                elif event.payload.get("restored"):
                    await self.conn.execute(_RESTORE, self.user, row.id, row.updated_at)
        await self.store.events.append(self.ctx, event, uow=self.work)

    @tenant_query
    async def versions(self, key: UUID, before: UUID | None, limit: int) -> list[FileVersion]:
        rows = await self.conn.fetch(_VERSIONS, self.user, key, before, None, limit)
        return [FileVersion(**dict(r)) for r in rows]

    @tenant_query
    async def version(self, key: UUID, version: UUID) -> FileVersion:
        row = await self.conn.fetchrow(_VERSIONS, self.user, key, None, version, 1)
        if row is None:
            raise Missing
        return FileVersion(**dict(row))

    @tenant_query
    async def append(self, row: FileVersion) -> None:
        await self.conn.execute(
            """
            INSERT INTO public.file_versions(owner_kind,owner_id,item_id,id,blob_sha256,author,message,created_at)
            VALUES ('user',$1,$2,$3,$4,$5,$6,$7)
        """,
            self.user,
            row.item_id,
            row.id,
            row.blob_sha256,
            row.author,
            row.message,
            row.created_at,
        )
        await self.conn.execute(
            """
            UPDATE public.blobs SET refcount=refcount+1,zero_since=NULL WHERE owner_id=$1 AND sha256=$2
        """,
            self.user,
            row.blob_sha256,
        )

    @tenant_query
    async def blob(self, sha: str) -> Blob | None:
        row = await self.conn.fetchrow(
            """
            SELECT sha256,size,media_type,storage_key,refcount,zero_since,preview,
                extracted_text IS NOT NULL AS extracted,
                coalesce((to_jsonb(b)->>'cached')::boolean,true) AS cached
            FROM public.blobs b WHERE owner_id=$1 AND sha256=$2
        """,
            self.user,
            sha,
        )
        return Blob(**dict(row)) if row else None

    @tenant_query
    async def reserve(self, row: Blob, now: datetime) -> None:
        await self.conn.execute(
            """
            INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,created_at,zero_since)
            VALUES('user',$1,$2,$3,$4,$5,$6,$6)
            ON CONFLICT (owner_id,sha256) DO UPDATE SET zero_since=EXCLUDED.zero_since
            WHERE public.blobs.refcount=0
        """,
            self.user,
            row.sha256,
            row.size,
            row.media_type,
            row.storage_key,
            now,
        )
        # Only a file that had left the server needs the columns of 0105; upgrade drills
        # also run this against older schemas.
        kept = await self.blob(row.sha256)
        if kept is not None and not kept.cached and kept.refcount == 0:
            await self.conn.execute(
                """
                UPDATE public.blobs SET cached=true,wanted_at=NULL
                WHERE owner_id=$1 AND sha256=$2 AND refcount=0
                """,
                self.user,
                row.sha256,
            )

    @tenant_query
    async def usage(self, now: datetime) -> tuple[int, int]:
        row = await self.conn.fetchrow(
            """
            SELECT (SELECT coalesce(sum(size),0) FROM public.blobs WHERE owner_id=$1 AND refcount>0) stored,
            (SELECT coalesce(sum(size),0) FROM public.upload_sessions
             WHERE owner_id=$1 AND expires_at>$2 AND completed_id IS NULL) pending
        """,
            self.user,
            now,
        )
        assert row is not None
        return int(row["stored"]), int(row["pending"])

    @tenant_query
    async def capacity(self) -> int:
        return int(
            await self.conn.fetchval(
                """
                SELECT coalesce(sum(h.max_bytes)/least(count(*),
                    coalesce((SELECT copies FROM public.library_storage WHERE owner_id=$1),2)),0)
                FROM public.library_hosts h JOIN public.devices d
                  ON d.id=h.device_id AND d.owner_id=h.owner_id
                WHERE h.owner_id=$1 AND d.revoked_at IS NULL HAVING count(*)>0
                """,
                self.user,
            )
            or 0
        )

    @tenant_query
    async def upload(self, key: UUID) -> Upload:
        row = await self.conn.fetchrow(
            "SELECT * FROM public.upload_sessions WHERE owner_id=$1 AND id=$2", self.user, key
        )
        if row is None:
            raise Missing
        data = dict(row)
        del data["owner_id"], data["owner_kind"]
        return Upload(**data)

    @tenant_query
    async def manifest(self, row: Upload) -> None:
        await self.conn.execute(
            _MANIFEST,
            self.user,
            row.id,
            row.scope_id,
            row.parent_id,
            row.name,
            row.size,
            row.part_size,
            row.expected_sha256,
            row.received,
            row.item_id,
            row.expected_version,
            row.expires_at,
            row.prepared_sha256,
            row.completed_id,
        )

    @tenant_query
    async def enqueue(self, draft: JobDraft, now: datetime) -> None:
        await self.store.queue.enqueue(draft, now, work=self.work)

    @tenant_query
    async def cache(self, sha: str, text: str, preview: bool) -> None:
        await self.conn.execute(
            """
            UPDATE public.blobs SET preview=CASE WHEN $4 THEN $3 ELSE preview END,
                extracted_text=CASE WHEN $4 THEN extracted_text ELSE $3 END
            WHERE owner_id=$1 AND sha256=$2 AND refcount>0
        """,
            self.user,
            sha,
            text,
            preview,
        )

    @tenant_query
    async def purge(self, cutoff: datetime, now: datetime) -> int:
        return int(await self.conn.fetchval(_PURGE, self.user, cutoff, now))

    @tenant_query
    async def expired(self, now: datetime) -> list[UUID]:
        rows = await self.conn.fetch(
            "DELETE FROM public.upload_sessions WHERE owner_id=$1 AND expires_at<=$2 RETURNING id",
            self.user,
            now,
        )
        return [r["id"] for r in rows]

    @tenant_query
    async def unreferenced(self, cutoff: datetime) -> list[Blob]:
        rows = await self.conn.fetch(
            """
            DELETE FROM public.blobs WHERE owner_id=$1 AND refcount=0 AND zero_since<=$2
            RETURNING sha256,size,media_type,storage_key,refcount,zero_since
        """,
            self.user,
            cutoff,
        )
        return [Blob(**dict(r)) for r in rows]
