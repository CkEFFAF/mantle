"""Store context traces and the prompt sizes needed for token calibration."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, maintenance, protect_owner

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX memory_embeddings_qwen3_idx ON public.memory_embeddings
          USING hnsw ((embedding::public.vector(1024)) public.vector_cosine_ops)
          WHERE model = 'Qwen/Qwen3-Embedding-0.6B' AND dim = 1024;
        CREATE INDEX memory_embeddings_bge_m3_idx ON public.memory_embeddings
          USING hnsw ((embedding::public.vector(1024)) public.vector_cosine_ops)
          WHERE model = 'BAAI/bge-m3' AND dim = 1024;
        CREATE TABLE public.memory_search_terms (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          term text COLLATE "C" NOT NULL,
          memory_id uuid NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, term, memory_id),
          FOREIGN KEY (memory_id, owner_kind, owner_id)
            REFERENCES public.memory_items (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX memory_search_terms_item_idx ON public.memory_search_terms (owner_id, memory_id);
        ALTER TABLE public.usage_records ADD COLUMN prompt_adapter text,
          ADD COLUMN prompt_bytes integer,
          ADD CONSTRAINT usage_records_prompt_sample_check CHECK (
            (prompt_adapter IS NULL AND prompt_bytes IS NULL) OR (
              prompt_adapter IS NOT NULL AND prompt_bytes IS NOT NULL
              AND pg_catalog.char_length(prompt_adapter) BETWEEN 1 AND 64
              AND prompt_bytes > 0 AND input_tokens > 0 AND outcome = 'ok'
            )
          );
        CREATE TABLE public.context_traces (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          run_id uuid NOT NULL,
          blocks jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(blocks) = 'array'),
          prefix_hash text NOT NULL CHECK (prefix_hash ~ '^[0-9a-f]{64}$'),
          tokens integer NOT NULL CHECK (tokens >= 0),
          used_item_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, run_id),
          FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.runs (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX context_traces_owner_created_idx ON public.context_traces (owner_id, created_at);
    """)
    enable_tenant_rls("context_traces")
    protect_owner("context_traces")
    enable_tenant_rls("memory_search_terms")
    allow_group_writes("memory_search_terms")
    protect_owner("memory_search_terms")
    _initialize_search_terms()
    op.execute("""
        GRANT SELECT, INSERT, UPDATE ON public.context_traces TO mantle_app;
        GRANT SELECT, DELETE ON public.context_traces TO mantle_maintenance;
        CREATE FUNCTION admin.purge_context_traces(p_now timestamptz)
        RETURNS bigint LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH expired AS (
            DELETE FROM public.context_traces
            WHERE created_at <= LEAST(p_now, pg_catalog.statement_timestamp()) - INTERVAL '30 days'
            RETURNING run_id
          )
          SELECT pg_catalog.count(*) FROM expired
        $$;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        ALTER FUNCTION admin.purge_context_traces(timestamptz) OWNER TO mantle_maintenance;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
        REVOKE ALL ON FUNCTION admin.purge_context_traces(timestamptz) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.purge_context_traces(timestamptz) TO mantle_app;
    """)


def _initialize_search_terms() -> None:
    # PostgreSQL cannot use the full-text predicate ahead of row-level security.
    # An indexed equality on one required lexeme narrows the exact full-text search.
    op.execute("""
        GRANT SELECT, INSERT, DELETE ON public.memory_search_terms TO mantle_app;
        GRANT SELECT (id, owner_kind, owner_id, status, search)
          ON public.memory_items TO mantle_maintenance;
        GRANT INSERT ON public.memory_search_terms TO mantle_maintenance;
    """)
    with maintenance():
        op.execute("""
            INSERT INTO public.memory_search_terms (owner_kind, owner_id, term, memory_id)
            SELECT m.owner_kind, m.owner_id, term, m.id FROM public.memory_items AS m
            CROSS JOIN pg_catalog.unnest(pg_catalog.tsvector_to_array(m.search)) AS term
            WHERE m.status IN ('active', 'archived');
        """)
    op.execute("""
        REVOKE INSERT ON public.memory_search_terms FROM mantle_maintenance;
        REVOKE SELECT (id, owner_kind, owner_id, status, search)
          ON public.memory_items FROM mantle_maintenance;
        CREATE FUNCTION public.mantle_sync_memory_search_terms() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            IF OLD.search = NEW.search AND OLD.status = NEW.status THEN
              RETURN NULL;
            END IF;
            DELETE FROM public.memory_search_terms
            WHERE owner_id = OLD.owner_id AND owner_kind = OLD.owner_kind AND memory_id = OLD.id;
          END IF;
          IF NEW.status IN ('active', 'archived') THEN
            INSERT INTO public.memory_search_terms (owner_kind, owner_id, term, memory_id)
            SELECT NEW.owner_kind, NEW.owner_id, term, NEW.id
            FROM pg_catalog.unnest(pg_catalog.tsvector_to_array(NEW.search)) AS term;
          END IF;
          RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION public.mantle_sync_memory_search_terms() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.mantle_sync_memory_search_terms() TO mantle_app;
        CREATE TRIGGER memory_items_search_terms AFTER INSERT OR UPDATE OF content, summary, status
          ON public.memory_items FOR EACH ROW EXECUTE FUNCTION public.mantle_sync_memory_search_terms();
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION admin.purge_context_traces(timestamptz)")
    op.execute("DROP TABLE public.context_traces")
    op.execute("DROP INDEX public.memory_embeddings_qwen3_idx, public.memory_embeddings_bge_m3_idx")
    op.execute("DROP TRIGGER memory_items_search_terms ON public.memory_items")
    op.execute("DROP FUNCTION public.mantle_sync_memory_search_terms()")
    op.execute("DROP TABLE public.memory_search_terms")
    op.execute(
        "ALTER TABLE public.usage_records DROP COLUMN prompt_bytes, DROP COLUMN prompt_adapter"
    )
