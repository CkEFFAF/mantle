"""Add records, their version history and typed links between them."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, protect_owner

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.records (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL,
          type text NOT NULL CHECK (type ~ '^[a-z][a-z0-9_.]{0,63}$'),
          schema_version integer NOT NULL CHECK (schema_version >= 1),
          title text NOT NULL CHECK (pg_catalog.char_length(title) <= 200),
          body jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(body) = 'object'),
          trust public.trust_level NOT NULL DEFAULT 'internal',
          provenance jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(provenance) = 'object'),
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_by jsonb NOT NULL,
          updated_by jsonb NOT NULL,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT records_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT records_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX records_owner_scope_idx "
        "ON public.records (owner_id, scope_id, updated_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX records_owner_type_idx "
        "ON public.records (owner_id, type, updated_at DESC, id DESC)"
    )
    enable_tenant_rls("records")
    allow_group_writes("records")
    protect_owner("records")
    op.execute(
        """
        CREATE TABLE public.record_versions (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          record_id uuid NOT NULL,
          version integer NOT NULL,
          title text NOT NULL,
          body jsonb NOT NULL,
          actor jsonb NOT NULL,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, record_id, version),
          CONSTRAINT record_versions_record_fkey FOREIGN KEY (record_id, owner_kind, owner_id)
            REFERENCES public.records (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    enable_tenant_rls("record_versions")
    allow_group_writes("record_versions")
    protect_owner("record_versions")
    op.execute(
        """
        CREATE TABLE public.record_links (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          src_id uuid NOT NULL,
          rel text NOT NULL CHECK (rel ~ '^[a-z][a-z0-9_]{0,31}$'),
          dst_id uuid NOT NULL,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, src_id, rel, dst_id),
          CONSTRAINT record_links_not_self_check CHECK (src_id <> dst_id),
          CONSTRAINT record_links_src_fkey FOREIGN KEY (src_id, owner_kind, owner_id)
            REFERENCES public.records (id, owner_kind, owner_id) ON DELETE CASCADE,
          CONSTRAINT record_links_dst_fkey FOREIGN KEY (dst_id, owner_kind, owner_id)
            REFERENCES public.records (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX record_links_owner_dst_idx ON public.record_links (owner_id, dst_id)")
    enable_tenant_rls("record_links")
    allow_group_writes("record_links")
    protect_owner("record_links")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.records TO mantle_app")
    op.execute("GRANT SELECT, INSERT ON public.record_versions TO mantle_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.record_links TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.record_links")
    op.execute("DROP TABLE public.record_versions")
    op.execute("DROP TABLE public.records")
