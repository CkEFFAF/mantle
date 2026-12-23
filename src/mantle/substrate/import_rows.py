"""Materialize private history in the transaction that advances its import checkpoint."""

from datetime import datetime
from uuid import UUID

from mantle.core.protocol import IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin

from .conversations_protocol import text_blocks
from .database import Connection, Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .imports_protocol import Entity, Fact, ImportErrorCode, ImportJob, Prepared
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .memory import PostgresMemoryStore, _item
from .memory_access_record import record_access
from .memory_lineage import append_lineage, snapshot
from .memory_protocol import EMBED_MEMORY, MemoryDraft
from .protocol import Owner
from .records import PostgresRecordStore
from .records_protocol import RecordDraft
from .scopes import _ENSURE_ROOT

_CONVERSATION = """
    INSERT INTO public.conversations
      (id,owner_kind,owner_id,kind,scope_id,title,archived_at,last_message_at,created_at,updated_at,provenance)
    VALUES ($1,'user',$2,$3,$4,$5,$6,$7,$8,$6,$9)
"""
_EXTEND = """
    UPDATE public.conversations SET last_message_at=greatest(last_message_at,$4)
      WHERE owner_id=$1 AND owner_kind='user' AND provenance ? 'import_job_id'
        AND provenance->>'import_job_id'=$2 AND provenance->>'original_id'=$3
      RETURNING id
"""
_MESSAGE = """
    INSERT INTO public.messages
      (id,owner_kind,owner_id,conversation_id,author_kind,author_id,role,content,text,status,trust,
       provenance,created_at,reply_to,routed_at)
    VALUES ($1,'user',$2,$3,$4,$5,$6,$7,$8,'complete','untrusted',$9,$10,$11,$12)
"""
_PARENTS = """
    SELECT id,provenance->>'original_id' AS source FROM public.messages
      WHERE owner_id=$1 AND conversation_id=$2 AND provenance ? 'import_job_id'
        AND provenance->>'original_id'=ANY($3::text[])
"""
_EPISODE = """
    INSERT INTO public.episodes (id, owner_kind,owner_id,scope_id,source_kind,source_id,
      through_message_id,started_at,ended_at,title,summary,message_ids,trust,provenance,
      created_at,updated_at,input_through_message_id)
    VALUES ($1,'user',$2,$3,'import',$4,$5,$6,$7,$8,$9,$10,'untrusted',$11,$12,$12,$5)
"""
_MATCH = """
    SELECT id FROM public.memory_items WHERE owner_kind='user' AND owner_id=$1 AND scope_id=$2
      AND kind='preference' AND tier='tentative' AND status='active' AND provenance ? 'import_job_id'
      AND md5(lower(content))=md5(lower($3)) AND lower(content)=lower($3)
      ORDER BY id LIMIT 1 FOR UPDATE
"""
_SOURCE = """
    INSERT INTO public.import_memory_sources
      (owner_kind,owner_id,job_id,memory_id,original_id,episode_id,statement_at,message_id)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING
"""
_SELECT_MEMORIES = """
    SELECT id,scope_id,provenance,status FROM public.memory_items m
    WHERE owner_id=$1 AND owner_kind='user' AND EXISTS (
        SELECT 1 FROM public.import_memory_sources s WHERE s.owner_id=$1 AND s.job_id=$2 AND s.memory_id=m.id
    ) ORDER BY id LIMIT 100 FOR UPDATE
"""
_SURVIVOR = """
    SELECT job_id,original_id,episode_id,statement_at,message_id FROM public.import_memory_sources
    WHERE owner_id=$1 AND memory_id=$2 AND job_id<>$3 ORDER BY job_id,original_id LIMIT 1
"""
_REMOVE_SOURCE = (
    "DELETE FROM public.import_memory_sources WHERE owner_id=$1 AND memory_id=$2 AND job_id=$3"
)
_REMOVE_MEMORY = "DELETE FROM public.memory_items WHERE owner_id=$1 AND id=$2 AND owner_kind='user'"
_REMOVE_LINEAGE = """
    DELETE FROM public.memory_lineage WHERE owner_id=$1 AND memory_id=$2 AND owner_kind='user'
        AND $3::text IN (before->'provenance'->>'import_job_id',after->'provenance'->>'import_job_id')
"""
_REASSIGN = """
    UPDATE public.memory_items SET provenance=$3,episode_id=$4,statement_at=$5,
      updated_at=$6,version=version+1
    WHERE owner_id=$1 AND id=$2 AND owner_kind='user' AND status<>'deleted'
    RETURNING *
"""
_ERASE = (
    """DELETE FROM public.episodes WHERE owner_id=$1 AND id IN (
       SELECT id FROM public.episodes WHERE owner_id=$1 AND owner_kind='user'
         AND provenance ? 'import_job_id' AND provenance->>'import_job_id'=$2 LIMIT 500)
       RETURNING id""",
    """DELETE FROM public.records WHERE owner_id=$1 AND id IN (
       SELECT id FROM public.records WHERE owner_id=$1 AND owner_kind='user'
         AND provenance ? 'import_job_id' AND provenance->>'import_job_id'=$2 LIMIT 500)
       RETURNING id""",
    """DELETE FROM public.record_versions WHERE owner_id=$1 AND owner_kind='user' AND (record_id,version) IN (
       SELECT record_id,version FROM public.record_versions WHERE owner_id=$1 AND owner_kind='user'
         AND provenance ? 'import_job_id' AND provenance->>'import_job_id'=$2 LIMIT 500)
       RETURNING record_id""",
    """DELETE FROM public.messages WHERE owner_id=$1 AND id IN (
       SELECT id FROM public.messages WHERE owner_id=$1 AND owner_kind='user'
         AND provenance ? 'import_job_id' AND provenance->>'import_job_id'=$2
         ORDER BY id DESC LIMIT 500)
       RETURNING id""",
    """DELETE FROM public.conversations WHERE owner_id=$1 AND id IN (
       SELECT id FROM public.conversations WHERE owner_id=$1 AND owner_kind='user'
         AND provenance ? 'import_job_id' AND provenance->>'import_job_id'=$2 LIMIT 500)
       RETURNING id""",
)


def _source(job: UUID, original: str) -> JsonObject:
    return {**origin("import", f"import:{job}"), "import_job_id": str(job), "original_id": original}


class ImportRows:
    def __init__(self, db: Database, events: PostgresEventLog, ids: IdSource, model: str | None):
        self.db = db
        self.ids = ids
        self.events = events
        self.jobs = PostgresJobQueue(db)
        self.memory = PostgresMemoryStore(db, events, embedding_model=model, ids=ids)
        self.records = PostgresRecordStore(db, events)

    async def write(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        job: ImportJob,
        items: list[Prepared],
        now: datetime,
    ) -> int:
        conn = unit.connection_for(self.db, ctx)
        assert job.options is not None
        root = f"user:{ctx.user_id}"
        await conn.execute(_ENSURE_ROOT, root, ctx.user_id, now)
        created = 0
        for entry in items:
            item = entry.entity
            scope = job.options.projects.get(item.project or "", root)
            links: dict[str, tuple[UUID, UUID]] = {}
            if item.kind == "document":
                await self.records.create(
                    ctx,
                    RecordDraft(
                        self.ids(),
                        scope,
                        "note",
                        {"text": item.text},
                        "untrusted",
                        _source(job.id, item.original_id),
                    ),
                    now,
                    work=unit,
                )
            if item.kind == "conversation":
                conversation, ids = await self._conversation(conn, ctx, job, item, scope, now)
                for topic in entry.topics:
                    evidence = ids[topic.first : topic.last + 1]
                    messages = item.messages[topic.first : topic.last + 1]
                    times = [m.created_at for m in messages]
                    episode = self.ids()
                    await conn.execute(
                        _EPISODE,
                        episode,
                        ctx.user_id,
                        scope,
                        conversation,
                        evidence[-1],
                        min(times),
                        max(times),
                        topic.title,
                        topic.summary,
                        evidence,
                        _source(job.id, item.original_id),
                        now,
                    )
                    for row, key in zip(messages, evidence, strict=True):
                        links[row.original_id] = (episode, key)
                    await self.jobs.enqueue(
                        JobDraft(
                            "background",
                            EMBED_MEMORY,
                            now,
                            f"memory.embed:episode:{episode}",
                            ctx.user_id,
                            {"episode_id": str(episode)},
                        ),
                        now,
                        work=unit,
                    )
                    await self.events.append(
                        ctx,
                        EventDraft(
                            Owner.user(ctx.user_id),
                            EventActor("system", None, "internal"),
                            "episode.closed",
                            {
                                "episode_id": str(episode),
                                "source_kind": "import",
                                "source_id": str(conversation),
                            },
                            scope_id=scope,
                            trust="untrusted",
                            provenance=_source(job.id, item.original_id),
                        ),
                        uow=unit,
                    )
            for fact in entry.facts:
                link = links.get(fact.original_id)
                created += await self._remember(ctx, unit, job.id, scope, fact, now, link)
        return created

    async def _conversation(
        self,
        conn: Connection,
        ctx: TenantContext,
        job: ImportJob,
        item: Entity,
        scope: str,
        now: datetime,
    ) -> tuple[UUID, list[UUID]]:
        assert job.preview is not None
        latest = max(row.created_at for row in item.messages)
        parents: dict[str, UUID] = {}
        if item.part:
            key = await conn.fetchval(_EXTEND, ctx.user_id, str(job.id), item.original_id, latest)
            if key is None:
                raise ImportErrorCode("missing_conversation")
            references = [m.parent for m in item.messages if m.parent]
            if references:
                parents = {
                    row["source"]: row["id"]
                    for row in await conn.fetch(_PARENTS, ctx.user_id, key, references)
                }
            conversation: UUID = key
        else:
            conversation = self.ids()
            kind = "direct" if scope == f"user:{ctx.user_id}" else "project"
            await conn.execute(
                _CONVERSATION,
                conversation,
                ctx.user_id,
                kind,
                scope,
                item.title,
                now,
                latest,
                item.at,
                {**_source(job.id, item.original_id), "recipe": job.preview.recipe},
            )
        ids = []
        rows = []
        for message in item.messages:
            user = message.role == "user"
            mid = self.ids()
            ids.append(mid)
            metadata = _source(job.id, message.original_id)
            metadata.update(
                recipe=job.preview.recipe,
                attachments=list(message.attachments),
                parent=message.parent,
            )
            # Job id is a non-routable attribution label. Never create an executable bot.
            rows.append(
                (
                    mid,
                    ctx.user_id,
                    conversation,
                    "user" if user else "bot",
                    ctx.user_id if user else job.id,
                    message.role,
                    text_blocks(message.text),
                    message.text,
                    metadata,
                    message.created_at,
                    parents.get(message.parent or ""),
                    now,
                )
            )
            parents[message.original_id] = mid
        await conn.executemany(_MESSAGE, rows)
        return conversation, ids

    async def _remember(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        job_id: UUID,
        scope: str,
        fact: Fact,
        now: datetime,
        link: tuple[UUID, UUID] | None,
    ) -> bool:
        conn = unit.connection_for(self.db, ctx)
        episode = link[0] if link else None
        memory_id = None
        if fact.kind == "preference" and not fact.expired:
            # Serialise identical preferences even when two archives finish together.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
                f"import:{ctx.user_id}:{scope}:{fact.text.casefold()}",
            )
            memory_id = await conn.fetchval(_MATCH, ctx.user_id, scope, fact.text)
        created = memory_id is None
        if created:
            memory_id = self.ids()
            item = await self.memory.remember(
                ctx,
                MemoryDraft(
                    memory_id,
                    scope,
                    fact.kind,
                    fact.text,
                    trust="untrusted",
                    confidence=0.5,
                    provenance=_source(job_id, fact.original_id),
                    valid_until=now if fact.expired else None,
                    tier="tentative",
                    episode_id=episode,
                    statement_at=fact.at,
                ),
                now,
                work=unit,
            )
            if link:
                # Episode-backed writes supply their own lineage and audit.
                await append_lineage(
                    conn,
                    self.ids(),
                    item,
                    "add",
                    None,
                    snapshot(item),
                    {"kind": "import", "import_job_id": str(job_id)},
                    now,
                    episode_id=episode,
                    evidence=(
                        {
                            "message_id": str(link[1]),
                            "at": fact.at.isoformat(),
                            "trust": "untrusted",
                        },
                    ),
                )
                await record_access(
                    conn,
                    ctx,
                    now,
                    "write",
                    (item.id,),
                    owner=item.owner,
                    scope=item.scope_id,
                    ids=self.ids,
                )
        await conn.execute(
            _SOURCE,
            ctx.user_id,
            job_id,
            memory_id,
            fact.original_id,
            episode,
            fact.at,
            link[1] if link else None,
        )
        return created

    async def undo(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, job_id: UUID, now: datetime
    ) -> bool:
        conn = unit.connection_for(self.db, ctx)
        rows = await conn.fetch(_SELECT_MEMORIES, ctx.user_id, job_id)
        for row in rows:
            other = await conn.fetchrow(_SURVIVOR, ctx.user_id, row["id"], job_id)
            primary = row["provenance"].get("import_job_id")
            if other is None and (primary == str(job_id) or row["status"] == "deleted"):
                if await conn.execute(_REMOVE_MEMORY, ctx.user_id, row["id"]) != "DELETE 1":
                    raise RuntimeError("Import memory cleanup conflict")
                await record_access(
                    conn, ctx, now, "forget", (row["id"],), scope=row["scope_id"], ids=self.ids
                )
                continue
            # Remove snapshots of the withdrawn source, including a manual edit's
            # before-image. The user's newer content and unrelated history survive.
            await conn.execute(_REMOVE_LINEAGE, ctx.user_id, row["id"], str(job_id))
            if primary == str(job_id) and other is not None:
                saved = await conn.fetchrow(
                    _REASSIGN,
                    ctx.user_id,
                    row["id"],
                    _source(other["job_id"], other["original_id"]),
                    other["episode_id"],
                    other["statement_at"],
                    now,
                )
                assert saved is not None
                survivor = _item(saved)
                await append_lineage(
                    conn,
                    self.ids(),
                    survivor,
                    "add",
                    None,
                    snapshot(survivor),
                    {"kind": "import", "import_job_id": str(other["job_id"])},
                    now,
                    episode_id=other["episode_id"],
                    evidence=(
                        {
                            "message_id": str(other["message_id"]),
                            "at": other["statement_at"].isoformat(),
                            "trust": "untrusted",
                        },
                    )
                    if other["message_id"]
                    else (),
                )
            await conn.execute(_REMOVE_SOURCE, ctx.user_id, row["id"], job_id)
            await record_access(
                conn, ctx, now, "edit", (row["id"],), scope=row["scope_id"], ids=self.ids
            )
        if rows:
            return False
        for statement in _ERASE:
            if await conn.fetch(statement, ctx.user_id, str(job_id)):
                return False
        return True
