"""Add memory items and their embeddings."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, protect_owner

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.memory_items (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL,
          kind text NOT NULL CHECK (kind IN (
            'fact', 'preference', 'decision', 'procedure', 'result', 'todo', 'profile')),
          content text NOT NULL CHECK (pg_catalog.char_length(content) BETWEEN 1 AND 4000),
          summary text CHECK (pg_catalog.char_length(summary) <= 200),
          importance real NOT NULL DEFAULT 0.5 CHECK (importance BETWEEN 0 AND 1),
          confidence real NOT NULL DEFAULT 1 CHECK (confidence BETWEEN 0 AND 1),
          trust public.trust_level NOT NULL DEFAULT 'internal',
          provenance jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(provenance) = 'object'),
          status text NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'superseded', 'archived', 'deleted')),
          superseded_by uuid,
          authority_bot_id uuid,
          valid_until timestamptz,
          last_used_at timestamptz,
          use_count integer NOT NULL DEFAULT 0 CHECK (use_count >= 0),
          feedback integer NOT NULL DEFAULT 0,
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          search tsvector GENERATED ALWAYS AS (
            pg_catalog.to_tsvector('pg_catalog.simple'::pg_catalog.regconfig,
              coalesce(summary, '') || ' ' || content)
          ) STORED,
          CONSTRAINT memory_items_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT memory_items_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id),
          CONSTRAINT memory_items_superseded_fkey FOREIGN KEY (superseded_by, owner_kind, owner_id)
            REFERENCES public.memory_items (id, owner_kind, owner_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX memory_items_owner_scope_idx "
        "ON public.memory_items (owner_id, scope_id, status, updated_at DESC)"
    )
    # The search column leads; owner filtering comes from the tenant policy on the heap rows.
    op.execute("CREATE INDEX memory_items_search_idx ON public.memory_items USING gin (search)")
    enable_tenant_rls("memory_items")
    allow_group_writes("memory_items")
    protect_owner("memory_items")
    op.execute(
        """
        CREATE TABLE public.memory_embeddings (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          memory_id uuid NOT NULL,
          model text NOT NULL CHECK (model ~ '^[A-Za-z0-9_.:/-]{1,128}$'),
          dim integer NOT NULL CHECK (dim BETWEEN 1 AND 4096),
          embedding public.vector NOT NULL CHECK (public.vector_dims(embedding) = dim),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, memory_id, model),
          CONSTRAINT memory_embeddings_memory_fkey FOREIGN KEY (memory_id, owner_kind, owner_id)
            REFERENCES public.memory_items (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    enable_tenant_rls("memory_embeddings")
    allow_group_writes("memory_embeddings")
    protect_owner("memory_embeddings")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.memory_items TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.memory_embeddings TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.memory_embeddings")
    op.execute("DROP TABLE public.memory_items")
