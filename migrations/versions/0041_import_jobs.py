"""Owner-scoped, resumable history imports and reversible memory contributions."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.conversations ADD COLUMN provenance jsonb NOT NULL DEFAULT '{}'
            CHECK (jsonb_typeof(provenance)='object');
        CREATE TABLE public.import_jobs (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            recipe text CHECK (recipe IN ('chatgpt','claude','octopus','mantle')),
            status text NOT NULL CHECK (status IN ('uploaded','parsing','preview','sampling',
              'importing','summarizing','writing','done','failed','cancelled','undoing','undone')),
            source_path text NOT NULL CHECK (source_path=id::text || '.upload'),
            source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
            options jsonb CHECK (jsonb_typeof(options)='object'),
            stats jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(stats)='object'),
            progress jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(progress)='object'),
            preview jsonb CHECK (jsonb_typeof(preview)='object'),
            error_code text CHECK (error_code ~ '^[a-z_]{1,64}$'),
            version bigint NOT NULL DEFAULT 1 CHECK (version>=1),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id)
        );
        CREATE UNIQUE INDEX import_jobs_active_source ON public.import_jobs (owner_id,source_sha256)
            WHERE status <> 'undone';
        CREATE INDEX import_jobs_recent ON public.import_jobs (owner_id,updated_at DESC,id DESC);
        CREATE TABLE public.import_memory_sources (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            job_id uuid NOT NULL,
            memory_id uuid NOT NULL,
            original_id text NOT NULL,
            episode_id uuid,
            statement_at timestamptz NOT NULL,
            message_id uuid,
            FOREIGN KEY (message_id,owner_kind,owner_id)
                REFERENCES public.messages (id,owner_kind,owner_id) ON DELETE SET NULL (message_id),
            PRIMARY KEY (owner_id,owner_kind,job_id,memory_id,original_id),
            FOREIGN KEY (owner_id,owner_kind,job_id)
                REFERENCES public.import_jobs (owner_id,owner_kind,id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id,owner_kind,owner_id)
                REFERENCES public.memory_items (id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (episode_id,owner_kind,owner_id)
                REFERENCES public.episodes (id,owner_kind,owner_id) ON DELETE SET NULL (episode_id)
        );
        CREATE INDEX import_memory_target ON public.import_memory_sources (owner_id,memory_id);
        CREATE INDEX import_memory_episode ON public.import_memory_sources (owner_id,episode_id);
    """)
    for table in ("import_jobs", "import_memory_sources"):
        enable_tenant_rls(table)
        protect_owner(table)
    for table in ("conversations", "messages", "episodes", "records", "memory_items"):
        op.execute(f"""CREATE INDEX {table}_import_job ON public.{table}
            (owner_id,(provenance->>'import_job_id'),id)
            WHERE provenance ? 'import_job_id'""")
    op.execute("""
        CREATE INDEX record_versions_import_job ON public.record_versions
            (owner_id,(provenance->>'import_job_id'),record_id) WHERE provenance ? 'import_job_id';
        CREATE UNIQUE INDEX imported_conversation_key ON public.conversations
          (owner_id,(provenance->>'import_job_id'),(provenance->>'original_id'))
          WHERE provenance ? 'import_job_id';
        CREATE UNIQUE INDEX imported_message_key ON public.messages
          (owner_id,conversation_id,(provenance->>'original_id'))
          WHERE provenance ? 'import_job_id';
        CREATE INDEX imported_preference ON public.memory_items
          (owner_id,scope_id,md5(lower(content))) WHERE kind='preference'
          AND status='active' AND tier='tentative' AND provenance ? 'import_job_id';
        GRANT SELECT, INSERT ON public.import_jobs TO mantle_app;
        GRANT UPDATE (recipe,status,options,stats,progress,preview,error_code,version,updated_at)
          ON public.import_jobs TO mantle_app;
        GRANT SELECT, INSERT, DELETE ON public.import_memory_sources TO mantle_app;


        CREATE POLICY import_delete ON public.memory_items AS RESTRICTIVE FOR DELETE TO mantle_app
          USING (owner_kind='user' AND EXISTS (
            SELECT 1 FROM public.import_memory_sources s
            JOIN public.import_jobs j ON (j.owner_id,j.owner_kind,j.id)=(s.owner_id,s.owner_kind,s.job_id)
            WHERE j.status='undoing' AND s.owner_id=memory_items.owner_id AND s.memory_id=memory_items.id
              AND (memory_items.status='deleted' OR (memory_items.provenance->>'kind'='import'
                   AND memory_items.provenance->>'import_job_id'=j.id::text))
              AND NOT EXISTS (SELECT 1 FROM public.import_memory_sources other
                 WHERE other.owner_id=s.owner_id AND other.memory_id=s.memory_id AND other.job_id<>s.job_id)
          ));
        CREATE POLICY import_delete ON public.memory_lineage AS RESTRICTIVE FOR DELETE TO mantle_app
          USING (owner_kind='user' AND EXISTS (
            SELECT 1 FROM public.import_memory_sources s
            JOIN public.import_jobs j ON (j.owner_id,j.owner_kind,j.id)=(s.owner_id,s.owner_kind,s.job_id)
            WHERE j.status='undoing' AND s.owner_id=memory_lineage.owner_id AND s.memory_id=memory_lineage.memory_id
              AND j.id::text IN (memory_lineage.before->'provenance'->>'import_job_id',
                                 memory_lineage.after->'provenance'->>'import_job_id')
          ));
        GRANT DELETE ON public.memory_items,public.memory_lineage TO mantle_app;
    """)
    for table in ("conversations", "messages", "record_versions"):
        extra = "AND archived_at IS NOT NULL" if table == "conversations" else ""
        op.execute(f"""
            CREATE POLICY import_delete ON public.{table} AS RESTRICTIVE FOR DELETE TO mantle_app
              USING (owner_kind='user' AND provenance->>'kind'='import' {extra} AND EXISTS (
                SELECT 1 FROM public.import_jobs j WHERE j.owner_id={table}.owner_id
                  AND j.status='undoing' AND j.id::text={table}.provenance->>'import_job_id'
              ));
            GRANT DELETE ON public.{table} TO mantle_app;
        """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM admin.jobs WHERE kind IN ('import.parse','import.write','import.undo');
        REVOKE DELETE ON public.conversations,public.messages,public.memory_items,public.memory_lineage FROM mantle_app;
        REVOKE DELETE ON public.record_versions FROM mantle_app;
        DROP POLICY import_delete ON public.record_versions;
        DROP INDEX public.record_versions_import_job;
        DROP POLICY import_delete ON public.conversations;
        DROP POLICY import_delete ON public.messages;
        DROP POLICY import_delete ON public.memory_items;
        DROP POLICY import_delete ON public.memory_lineage;
        DROP INDEX public.imported_preference;
        DROP INDEX public.imported_message_key;
        DROP INDEX public.imported_conversation_key;
    """)
    for table in ("conversations", "messages", "episodes", "records", "memory_items"):
        op.execute(f"DROP INDEX public.{table}_import_job")
    op.execute("""
        DROP TABLE public.import_memory_sources;
        DROP TABLE public.import_jobs;
        ALTER TABLE public.conversations DROP COLUMN provenance;
    """)
